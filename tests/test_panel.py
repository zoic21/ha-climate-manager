"""Drive the actual HA frontend and Climate Manager WebSocket API on loopback."""

import asyncio
import json
import os
import re
import time
from copy import deepcopy
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest
import yaml
from benchmark_conditions import room as make_room
from benchmark_conditions import setup_rooms
from homeassistant.components import frontend
from homeassistant.components.websocket_api import commands
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from playwright.async_api import async_playwright, expect

from custom_components.climate_manager.physics import ComfortEstimate


async def open_panel(page, hass, url, *, group="system-admin", path=""):
    # Home Assistant automatically makes the first user the owner.
    if group != "system-admin":
        await hass.auth.async_create_user("Owner", group_ids=["system-admin"])
    user = await hass.auth.async_create_user("Test", group_ids=[group])
    assert user.is_admin == (group == "system-admin")
    refresh = await hass.auth.async_create_refresh_token(user, client_id=url + "/")
    tokens = {
        "hassUrl": url,
        "clientId": url + "/",
        "access_token": hass.auth.async_create_access_token(refresh),
        "expires": 4102444800000,
        "expires_in": 1800,
        "refresh_token": refresh.token,
        "token_type": "Bearer",
    }
    await page.add_init_script(
        f"if (location.origin === {json.dumps(url)}) {{"
        f"localStorage.setItem('hassTokens', JSON.stringify({json.dumps(tokens)}));"
        "localStorage.setItem('selectedLanguage', JSON.stringify('fr'));}"
    )
    await page.goto(url + "/climate-manager" + path, wait_until="domcontentloaded")
    config = hass.data[frontend.DATA_PANELS]["climate-manager"].config["_panel_custom"]
    panel = page.locator(config["name"])
    # Allow for cold HA frontend startup with concurrent browser workers.
    await panel.locator("ha-card").first.wait_for(timeout=15000)
    # HA loads the mobile sheet and fonts after the first card is visible.
    await panel.evaluate("""async el => {
        await el.sheetReady;
        await document.fonts.ready;
    }""")
    return panel


async def wait_for_sheet(panel):
    """Wait for the native sheet to reach its final position before interacting."""
    sheet = panel.locator(".mobile-sheet .sheet.show")
    await expect(sheet).to_be_visible()
    await sheet.evaluate("""async el => {
        await Promise.allSettled(el.getAnimations().map(a => a.finished));
    }""")


async def select_numeric_condition(page, *, mobile):
    """Wait for HA to mount the mobile picker before filling its search field."""
    picker = page.locator("add-automation-element-dialog")
    if mobile:
        await expect(
            picker.locator("ha-bottom-sheet dialog.open:not(.show)")
        ).to_be_visible()
    search = picker.get_by_placeholder("Rechercher", exact=True)
    await search.fill("numérique")
    await expect(search).to_have_value("numérique")
    await picker.get_by_text("État numérique", exact=True).click()


async def select_entity(picker, name, *, mobile):
    """Select an option in the active HA picker after its sheet has opened."""
    await picker.click()
    if mobile:
        # The options are already visible while the native drawer slides in.
        sheet = picker.locator("ha-bottom-sheet dialog.open:not(.show)")
        await expect(sheet).to_be_visible()
    await picker.get_by_role("option").get_by_text(name, exact=True).click()


def increase_setpoint(drawer):
    return drawer.locator(".stepper").filter(has_text="Consigne").locator(".plus")


async def delete_from_drawer(drawer):
    menu = drawer.locator("ha-dialog-header ha-dropdown")
    await menu.get_by_role("button").click()
    option = menu.locator("ha-dropdown-item").filter(has_text="Supprimer")
    await expect(option).to_have_attribute("variant", "danger")
    await option.click()


async def fits(panel, *, editing=True):
    assert await panel.evaluate("""el => [el, el.shadowRoot.querySelector('main'),
        ...el.shadowRoot.querySelectorAll('ha-card, article')]
        .every(n => n.scrollWidth <= n.clientWidth + 1)""")
    # Only inspect actions created by the panel, not the internals of HA selectors.
    missing = await panel.evaluate("""el => [...el.shadowRoot.querySelectorAll(
        'ha-button,ha-dropdown-item,ha-list-item-button'
    )].filter(n => !n.querySelector(
        ':scope > ha-icon:is([slot=start],[slot=icon]), :scope > [slot=start] ha-icon, ' +
        ':scope > .day-label[slot=start] ~ ha-icon[slot=end], .room-name ha-icon'
    )).map(n => n.headline || n.textContent)""")
    assert not missing
    if editing:
        await expect(
            panel.locator(
                'ha-button[slot="fab"], .drawer ha-dialog-header > ha-icon-button[slot="navigationIcon"]'
            )
        ).to_be_in_viewport(ratio=1)
        await expect(
            panel.locator(".drawer").get_by_role("button", name="Valider", exact=True)
        ).to_have_count(0)


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 402)])
async def test_overview_grid(climate_server, monkeypatch, tmp_path, engine, width):
    """The same tiles accommodate long names, real faults and live valve feedback."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = [*setup_rooms(hass), make_room(7), make_room(8)]
    names = [
        "Séjour",
        "Bureau",
        "Chambre principale",
        "Chambre Émilie",
        "Salle de bain",
        "Salle d’eau",
        "Entrée",
        "Centre",
        ("ChambreDesInvitésAvecUnTrèsLongNomSansEspaces" * 3)[:100],
    ]
    for i, item in enumerate(rooms):
        item.update(name=names[i], rules=[])
        target = [20, 18, 18, 19, 21.5, 18, 17, 19.5, 17][i]
        item["profiles"]["night"]["temperature"] = target
        item["profiles"]["home"]["temperature"] = target
        if i in (0, 2, 4):
            for key in ("night", "home"):
                item["profiles"][key]["tolerance"] = 0.5
        if i == 8:
            item["profiles"]["night"]["name"] = ("Nuit des invités en semaine " * 4)[
                :100
            ].strip()
            item["profiles"]["home"]["name"] = ("Confort des invités le week-end " * 4)[
                :100
            ].strip()
        item["plans"][0]["week"] = [
            [
                {"start": 0, "end": 420, "target": "night"},
                {"start": 420, "end": 1440, "target": "home"},
            ]
            for _ in range(7)
        ]
        # Stable profiles with the same times on every test run.
        if i in (0, 3, 6):
            key = {0: "home", 3: "night", 6: "idle"}[i]
            item["profiles"][key]["temperature"] = target
            item["plans"][0]["week"] = [
                [{"start": 0, "end": 1440, "target": key}] for _ in range(7)
            ]
        if i == 7:
            hass.states.async_set("sensor.linge", "61")
            item["rules"] = [
                {
                    "nom": "Séchage du linge",
                    "temperature": target,
                    "conditions": [
                        {
                            "condition": "numeric_state",
                            "entity_id": "sensor.linge",
                            "above": 57,
                        }
                    ],
                }
            ]
        hass.states.async_set(
            item["climate"],
            "heat",
            {
                "temperature": 16 if i == 1 else target,
                "current_temperature": target + 0.3,
                "current_humidity": 100 if i == 8 else 57 + i,
                "hvac_action": "heating" if i in (0, 3, 4) else "idle",
                "hvac_modes": ["heat", "off"],
                "supported_features": 1,
            },
        )
    await manager.replace(0, {**manager.config, "rooms": rooms})
    await manager.ctrl.async_mode(rooms[4]["id"], True)
    await hass.async_block_till_done()
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 874},
            timezone_id="America/Los_Angeles",
            is_mobile=width < 600,
            has_touch=width < 600,
            color_scheme="dark",
            service_workers="block",
        )
        page.set_default_timeout(5000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        panel = await open_panel(page, hass, url)
        await expect(panel.locator("hass-tabs-subpage")).to_have_js_property(
            "mainPage", True
        )
        cards = panel.locator("ha-card.compact")
        await expect(cards).to_have_count(9)
        await expect(cards.locator(".humidity")).to_have_count(0)
        await expect(cards.locator(".room-footer .measurements")).to_have_count(9)
        drying = cards.nth(7).locator(".reason .caption")
        await expect(drying).to_have_text("Séchage du linge")
        assert await drying.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        for index, name in [(0, "Confort"), (3, "Nuit"), (6, "Éco")]:
            source = cards.nth(index).locator(".reason .source")
            await expect(source).to_have_text(name)
            await expect(source.locator("ha-icon")).to_be_visible()
        # Read all colors in one frame, as HA can refresh the tiles on startup.
        colors = await cards.evaluate_all("""cards => [0, 3, 6].map(i => {
            const label = cards[i].querySelector(".reason .source");
            return [getComputedStyle(label).color, getComputedStyle(label.querySelector("ha-icon")).color];
        })""")
        assert all(label and label == icon for label, icon in colors)
        assert len({label for label, _ in colors}) == 3
        await expect(cards.nth(4).locator(".mode-badge ha-icon")).to_have_js_property(
            "icon", "mdi:hand-back-right"
        )
        await expect(cards.first.locator(".mode-badge ha-icon")).to_have_js_property(
            "icon", "mdi:autorenew"
        )
        await expect(cards.nth(1).locator(".reason")).to_have_text("Écart de consigne")
        await expect(panel.locator(".heat-badge")).to_have_count(0)
        await expect(panel.locator(".temperature-wave")).to_have_count(9)
        await expect(panel.locator(".temperature-wave.heating:visible")).to_have_count(
            3
        )
        await expect(cards.nth(4).locator(".temperature-wave.heating")).to_be_visible()
        # Only the active adaptive profiles, both heating and idle. Room 4 is manual.
        await expect(cards.locator(".profile-range")).to_have_text(
            ["19,5° – 20,5°", "17,5° – 18,5°"]
        )
        change = datetime.fromisoformat(manager.ctrl.status[rooms[2]["id"]]["next"])
        end = change.astimezone(ZoneInfo("Europe/Paris")).strftime("%H:%M")
        until = cards.nth(2).locator(".until")
        await expect(until).to_contain_text(end)
        if width < 600:
            await expect(until).to_be_hidden()
            await page.add_style_tag(
                content=""":root {
                --app-safe-area-inset-top: 62px !important;
                --app-safe-area-inset-bottom: 34px !important;
            }"""
            )
            nav = panel.locator("nav.bottom-bar").first
            last = await cards.nth(7).bounding_box()
            assert last["y"] + last["height"] <= (await nav.bounding_box())["y"] + 1
        else:
            await expect(until.locator("b")).to_be_visible()
            await expect(until.locator("b")).to_have_text("Jusqu’à")
        await page.screenshot(path=tmp_path / "overview.png")
        height = await cards.first.evaluate("el => getComputedStyle(el).height")
        if width < 600:
            assert height == "148px"
        hass.states.async_set(rooms[5]["climate"], "unavailable")
        offline = cards.nth(5)
        await expect(offline.locator(".reason")).to_have_text("Vanne hors ligne")
        await expect(offline.locator(".temperature-wave.heating")).to_be_hidden()
        steps = offline.locator(".setpoint ha-icon-button")
        await expect(steps).to_have_count(2)
        for step in await steps.all():
            await expect(step).to_have_js_property("disabled", True)
        await page.screenshot(path=tmp_path / "fault.png")
        # HA may replace the card while the valve status is being refreshed.
        await expect(offline).to_have_css("height", height)
        for size in [402, 375, 320] if width < 600 else [1280, 1024, 1440]:
            await page.set_viewport_size({"width": size, "height": 874})
            await fits(panel, editing=False)
            assert await cards.locator(".profile-range").evaluate_all("""ranges =>
                ranges.every(range => {
                    const box = range.getBoundingClientRect();
                    const card = range.closest('ha-card');
                    const footer = card.querySelector('.room-footer').getBoundingClientRect();
                    return box.bottom <= footer.top &&
                        [...card.querySelectorAll('.temperature-wave i')].every(
                            tick => tick.getBoundingClientRect().bottom <= box.top);
                })""")
            columns = 2 if size < 600 else 3
            layout = await cards.evaluate_all("""cards => cards.map(c => {
                const b = c.getBoundingClientRect();
                const rows = [...c.children].map(n => n.getBoundingClientRect().top - b.top);
                const overflow = [...c.querySelectorAll('.setpoint, .measurements, .room-top, .room-footer, .reason')]
                  .filter(n => n.scrollWidth > n.clientWidth + 1).map(n => n.className);
                const reason = c.querySelector('.reason').getBoundingClientRect();
                const air = c.querySelector('.measurements').getBoundingClientRect();
                return {x:b.x, rows, overflow, aligned: reason.right <= air.left &&
                    Math.abs(reason.top - air.top) < 1 && air.right <= b.right};
            })""")
            assert len({c["x"] for c in layout}) == columns
            for c in layout:
                assert not c["overflow"]
                assert c["aligned"] and len(c["rows"]) == 3
                assert c["rows"] == pytest.approx(layout[0]["rows"], abs=1)
            await page.screenshot(path=tmp_path / f"grid-{size}.png")
        await offline.locator(".reason").click()
        detail = panel.locator(".room-detail")
        if width < 600:
            await expect(detail.locator("ha-bottom-sheet dialog")).to_be_visible()
        else:
            await expect(panel.locator("ha-card.drawer.room-detail")).to_be_visible()
            bounds = await detail.bounding_box()
            assert bounds["x"] + bounds["width"] == pytest.approx(1440 - 24, abs=1)
            handle = detail.get_by_role("separator", name="Largeur du volet")
            await handle.press("ArrowRight")
            assert (await detail.bounding_box())["width"] == bounds["width"] - 16
        await expect(detail.locator("ha-alert")).to_contain_text("indisponible")
        await expect(detail.locator(".room-body > .row")).to_contain_text("18 °C")
        await expect(detail.locator(".room-control")).to_have_count(0)
        await expect(detail.locator("ha-switch")).to_have_js_property("disabled", True)
        await expect(
            detail.get_by_role("button", name="Analyse", exact=True)
        ).to_be_in_viewport(ratio=0.95)
        await page.screenshot(path=tmp_path / "offline.png")
        await detail.get_by_role("button", name="Fermer").click()
        await cards.last.locator(".room-title").click()
        await expect(panel.get_by_role("dialog")).to_have_accessible_name(names[-1])
        await expect(detail.locator("ha-dialog-header .header-title")).to_be_visible()
        assert await detail.locator(".room-body").evaluate(
            "d => d.scrollWidth <= d.clientWidth"
        )
        await expect(detail.locator(".source .profile-label")).to_have_text(
            manager.ctrl.status[rooms[-1]["id"]]["profile_name"]
        )
        assert await detail.locator(".source").evaluate("""n => {
            const name = n.querySelector('.profile-label');
            const end = n.querySelector('.next');
            const a = name.getBoundingClientRect(), b = end.getBoundingClientRect();
            return name.scrollWidth <= name.clientWidth + 1 &&
                (a.right <= b.left || a.bottom <= b.top) &&
                end.scrollWidth <= end.clientWidth + 1;
        }""")
        await expect(
            detail.get_by_role("button", name="Analyse", exact=True)
        ).to_be_in_viewport(ratio=0.95)
        await page.screenshot(path=tmp_path / "long.png")
        await page.keyboard.press("Escape")
        await expect(detail).to_have_count(0)
        await expect(cards.last.locator(".room-title")).to_be_focused()
        # Both the mobile tile and the desktop menu open the correct room.
        if width < 600:
            await cards.nth(2).locator(".reason").click()
        else:
            await (
                cards.nth(2)
                .get_by_role("button", name="Détails · Chambre principale")
                .click()
            )
        await expect(panel.get_by_role("dialog")).to_have_accessible_name(names[2])
        await expect(detail.locator(".profile-range")).to_have_count(0)
        if width < 600:
            assert await detail.locator('[slot="headerTitle"]').evaluate(
                "el => el.scrollHeight <= el.clientHeight + 1"
            )
        await expect(detail.locator(".transition .hours")).to_contain_text(end)
        await expect(detail.locator(".source .next")).to_have_count(0)
        await expect(detail.locator(".room-actions, .openings")).to_have_count(0)
        tools = detail.locator(".room-tools")
        analysis = tools.locator("ha-switch + ha-icon-button")
        await expect(
            analysis.get_by_role("button", name="Analyse", exact=True)
        ).to_be_in_viewport(ratio=0.95)
        await expect(analysis.locator("ha-icon")).to_have_js_property(
            "icon", "mdi:chart-line"
        )
        await expect(analysis).to_have_text("")
        await expect(
            tools.locator("ha-icon-button + ha-icon-button").get_by_role(
                "button", name="Réglages et planning"
            )
        ).to_be_in_viewport(ratio=0.95)
        await expect(
            detail.locator(".room-body").get_by_role("button", name="Analyse")
        ).to_have_count(0)
        await page.screenshot(path=tmp_path / "actions.png")
        await detail.get_by_role("button", name="Analyse").click()
        await expect(page).to_have_url(
            url + "/climate-manager/analysis/" + rooms[2]["id"]
        )
        await expect(panel.locator(".thermal footer ha-button")).to_have_text("Détails")
        await panel.locator('nav a[href="/climate-manager/overview"]').click()
        await open_room(panel, cards.nth(2))
        await detail.get_by_role("button", name="Réglages et planning").click()
        await expect(page).to_have_url(url + "/climate-manager/rooms/" + rooms[2]["id"])
        await expect(panel.locator(".room-settings")).to_be_visible()
        await expect(panel.locator(".week")).to_be_visible()
        await expect(panel.locator(".drawer")).to_have_count(0)
        assert not errors
        await browser.close()


async def open_room(panel, card):
    await card.locator(".room-title").click()
    detail = panel.locator(".room-detail")
    await expect(panel.get_by_role("dialog")).to_be_visible()
    return detail


async def open_settings(panel):
    detail = await open_room(panel, panel.locator("ha-card.compact").first)
    await detail.get_by_role("button", name="Réglages").click()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("webkit", 320), ("chromium", 1280)])
async def test_panel_theme(climate_server, monkeypatch, engine, width):
    """Keep Signature overrides across views, including the compact mobile layout."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    room = dict(setup_rooms(hass)[0], rules=[])
    await entry.runtime_data.replace(0, {"rooms": [room], "common_rules": []})
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 800},
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
        )
        panel = await open_panel(page, hass, url)
        await expect(panel.locator(".compact")).to_have_css("border-radius", "22px")
        await panel.evaluate("""p => {
            p.style.setProperty("--signature-card-border-radius", "24px");
            p.style.setProperty("--signature-card-border-color", "rgb(80, 72, 92)");
            p.style.setProperty("--signature-card-box-shadow", "none");
            p.style.setProperty("--signature-icon-border-radius", "9px");
            p.style.setProperty("--signature-name-font-size", "15px");
        }""")

        async def themed_cards(selector):
            await expect(panel.locator(selector).first).to_be_visible()
            cards = panel.locator("main ha-card:not(.room-settings)")
            await expect(cards.first).to_be_visible()
            for card in await cards.all():
                await expect(card).to_have_css("border-radius", "24px")
                await expect(card).to_have_css("border-color", "rgb(80, 72, 92)")
                await expect(card).to_have_css("box-shadow", "none")
            await fits(panel, editing=False)

        await themed_cards(".compact")
        await expect(panel.locator(".room-title span")).to_have_css("font-size", "15px")
        steps = panel.locator(".setpoint ha-icon-button")
        assert await steps.evaluate_all("""buttons => buttons.length === 2 &&
            buttons.every(b => b.offsetWidth >= 44 && b.offsetHeight >= 44 &&
                getComputedStyle(b).borderRadius === "9px" &&
                getComputedStyle(b, "::before").borderRadius === "9px")""")
        for scheme, accent in [
            ("dark", "rgb(255, 159, 60)"),
            ("light", "rgb(183, 73, 0)"),
        ]:
            await page.emulate_media(color_scheme=scheme)
            await expect(steps.first).to_have_css("color", accent)
            await expect(steps.last).to_have_css("color", accent)

        await panel.locator('nav a[href="/climate-manager/rooms"]').click()
        await themed_cards(".schedules-view")
        await panel.locator(".modes").get_by_role("button", name="Profils").click()
        await themed_cards(".profile-room")
        await panel.locator(".profile-room .room-name").click()
        await themed_cards(".room-controls")
        await expect(panel.locator(".room-settings")).to_have_css("border-width", "0px")
        await panel.locator('nav a[href="/climate-manager/analysis"]').click()
        await themed_cards(".heat-row")
        await expect(panel.locator(".heat-row .room-symbol")).to_have_css(
            "border-radius", "9px"
        )
        await panel.locator(".heat-row .room-name").click()
        await themed_cards(".thermal")
        await panel.locator('nav a[href="/climate-manager/config"]').click()
        await themed_cards(".common-rules")
        await expect(panel.locator(".common-rules ha-icon-button").first).to_have_css(
            "color", "rgb(183, 73, 0)"
        )
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("webkit", 320), ("chromium", 1280)])
async def test_profile_style(climate_server, monkeypatch, tmp_path, engine, width):
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    room = dict(setup_rooms(hass)[0], rules=[])
    await manager.replace(0, {"rooms": [room], "common_rules": []})
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 740},
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
        )
        page.set_default_timeout(8000)
        panel = await open_panel(page, hass, url, path="/rooms/room_0")
        drawer = panel.locator(".drawer")
        name = drawer.get_by_role("textbox", name="Nom du profil")
        picker = drawer.locator("ha-icon-picker")
        swatch = drawer.locator(".profile-style ha-color-picker")
        await panel.get_by_role("button", name="Créer un profil").click()
        await expect(swatch).to_have_js_property("value", "#f47719")
        await name.fill("Vacances")
        await expect(picker).to_have_js_property("value", "mdi:palm-tree")
        # Follow a live HA theme change, including the native tab and button.
        for scheme, accent in [
            ("light", "rgb(183, 73, 0)"),
            ("dark", "rgb(255, 159, 60)"),
        ]:
            await page.emulate_media(color_scheme=scheme)
            await expect(panel.locator("nav ha-tab[active]")).to_have_css(
                "color", accent
            )
            if width >= 600:
                await expect(drawer).to_have_css("border-top-color", accent)
            await expect(swatch).to_have_js_property("value", "#008ba8")
            assert await panel.evaluate("""p =>
                getComputedStyle(p.parentElement).getPropertyValue('--primary-color')
                    !== getComputedStyle(p).getPropertyValue('--primary-color')""")
        await drawer.get_by_role("button", name="Fermer", exact=True).click()
        await (
            panel.locator(".profile")
            .get_by_role("button", name=re.compile("^Éco"))
            .click()
        )
        await expect(picker).to_have_js_property("value", "mdi:leaf")
        await expect(swatch).to_have_js_property("value", "#129685")
        await name.fill("Travail à domicile")
        await expect(picker).to_have_js_property("value", "mdi:leaf")
        await picker.evaluate("""el=>el.dispatchEvent(new CustomEvent("value-changed",
            {detail:{value:"mdi:laptop"},bubbles:true,composed:true}))""")
        await expect(drawer.locator(".profile-preview")).to_have_count(0)
        await drawer.locator(".profile-style").evaluate(
            "el=>el.style.setProperty('--purple-color', '#9740bc')"
        )
        await swatch.evaluate(
            """el=>{
              el.dispatchEvent(new CustomEvent('value-changed',
                {detail:{value:'purple'}, bubbles:true, composed:true}));
            }"""
        )
        assert await drawer.locator(".profile-style").evaluate(
            "el=>el.scrollWidth <= el.clientWidth"
        )
        await drawer.locator(".tolerance .plus").click()
        await expect(drawer.locator(".tolerance")).to_contain_text(
            "De 17,5 °C à 18,5 °C"
        )
        await fits(panel)
        await page.screenshot(path=tmp_path / "profile.png")
        await drawer.get_by_role("button", name="Fermer", exact=True).click()
        await expect(
            panel.get_by_role("button", name="Enregistrer", exact=True)
        ).to_have_css("background-color", "rgb(183, 73, 0)")
        assert "color" not in manager.config["rooms"][0]["profiles"]["idle"]
        await panel.get_by_role("button", name="Enregistrer", exact=True).click()
        await expect(
            panel.get_by_role("button", name="Enregistrer", exact=True)
        ).to_be_hidden()
        saved = manager.config["rooms"][0]["profiles"]["idle"]
        assert saved["tolerance"] == 0.5
        await expect(panel.locator(".profile .profile-margin")).to_have_text("± 0,5 °C")
        assert (saved["color"], saved["icon"]) == ("#9740bc", "mdi:laptop")
        await panel.locator('nav a[href="/climate-manager/overview"]').click()
        card = panel.locator("ha-card.compact")
        await expect(card.locator(".source ha-icon")).to_have_js_property(
            "icon", "mdi:laptop"
        )
        assert (
            await card.locator(".source").evaluate(
                "n=>n.style.getPropertyValue('--accent')"
            )
            == "#9740bc"
        )
        detail = await open_room(panel, card)
        await expect(
            detail.locator(".source .profile-label ha-icon").first
        ).to_have_js_property("icon", "mdi:laptop")
        await expect(detail.locator(".source .profile-label")).to_have_text(
            "Travail à domicile"
        )
        assert (
            await detail.locator(".source .profile-label").evaluate(
                "n=>n.style.getPropertyValue('--accent')"
            )
            == "#9740bc"
        )
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("webkit", 390), ("chromium", 1280)])
async def test_profile_setpoints(climate_server, monkeypatch, tmp_path, engine, width):
    """Match by name and temperature, then stage only checked rooms until Save."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass) + [make_room(7)]
    for room in rooms:
        room["profiles"]["night"]["temperature"] = 18
        room["profiles"]["holidays"] = {
            "name": "Vacances",
            "temperature": 16,
            "tolerance": 0,
        }
    rooms[0]["profiles"]["night"]["temperature"] = 20
    rooms[1]["profiles"]["night"]["temperature"] = 19.5
    rooms[2]["name"] = "Chambre principale"
    await manager.replace(0, {"rooms": rooms, "common_rules": []})
    original = deepcopy(manager.config)
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 874},
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
            locale="fr-FR",
        )
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        panel = await open_panel(page, hass, url, path="/rooms")
        await panel.locator(".modes").get_by_role("button", name="Profils").click()
        view = panel.locator(".profiles-view")
        palette = view.locator(".profile-filters")
        tiles = view.locator(".profile-room")
        drawer = panel.locator(".drawer")
        lower = drawer.get_by_role("button", name="Baisser de 0,5 °C")
        close = drawer.get_by_role("button", name="Fermer", exact=True)
        save = panel.get_by_role("button", name="Enregistrer", exact=True)
        await expect(tiles).to_have_count(8)
        await expect(tiles.first.locator(".profile-values button")).to_have_count(5)
        await fits(panel, editing=False)
        await page.screenshot(path=tmp_path / "profiles.png")
        await palette.get_by_role("button", name="Nuit").click()
        groups = view.locator(".profile-group")
        await expect(groups).to_have_count(3)
        await expect(groups.first.locator(".room-name")).to_have_count(6)
        await expect(groups.first).to_contain_text("18 °C")
        await page.screenshot(path=tmp_path / "groups.png")
        await groups.first.locator(".group-level").click()
        await expect(drawer.locator("input:checked")).to_have_count(6)
        count = drawer.locator(".setpoint-summary .muted").last
        await expect(count).to_have_text("6 / 6")
        await lower.click()
        await expect(count).to_have_text("6 / 6")
        await drawer.get_by_role("checkbox", name="Bureau 7").uncheck()
        await expect(count).to_have_text("5 / 6")
        await expect(drawer.locator("label.updated")).to_have_count(5)
        await fits(panel)
        await page.screenshot(path=tmp_path / "batch.png")
        await close.click()
        await expect(groups).to_have_count(4)
        await expect(groups.first).to_contain_text("17,5 °C")
        await expect(save).to_be_visible()
        assert manager.config == original
        expected = deepcopy(original)
        for room in expected["rooms"][2:7]:
            room["profiles"]["night"]["temperature"] = 17.5
        assert await panel.evaluate("el => el.config") == expected

        # A room link in a group edits just that member. Closing updates only the draft.
        await groups.first.locator(".room-name").nth(2).click()
        await lower.click()
        await drawer.get_by_role("button", name="Fermer").click()
        expected["rooms"][4]["profiles"]["night"]["temperature"] = 17
        assert await panel.evaluate("el => el.config") == expected
        await palette.get_by_role("button", name="Tous").click()
        await tiles.first.get_by_role("button", name=re.compile("Nuit")).click()
        await lower.click()
        await close.click()
        expected["rooms"][0]["profiles"]["night"]["temperature"] = 19.5
        assert manager.config == original
        await save.click()
        await expect(save).to_be_hidden()
        assert manager.config == expected

        # Reopened configuration with different local IDs, a missing profile,
        # an unrelated name using the old ID and two identical custom icons.
        changed = deepcopy(expected)
        other = changed["rooms"][3]["profiles"]
        other["evening"] = dict(
            other.pop("night"), name="NUIT", icon="mdi:book", color="#8822bb"
        )
        other["night"] = dict(other["evening"], name="Lecture du soir")
        del changed["rooms"][4]["profiles"]["night"]
        await manager.replace(manager.revision, changed)
        await expect(panel).to_have_js_property("revision", manager.revision)
        await expect(tiles.nth(3)).to_contain_text("Lecture du soir")
        await palette.get_by_role("button", name="Nuit").click()
        await expect(view.locator(".group-list .room-name")).to_have_count(7)
        await expect(groups.first.locator(".room-name")).to_have_count(4)
        await groups.first.locator(".group-level").click()
        if width < 600:
            await wait_for_sheet(panel)
        display = drawer.locator(".profile-adjust strong")
        await expect(display).to_have_text("17,5 °C")
        await lower.click()
        await expect(display).to_have_text("17 °C")
        boxes = drawer.get_by_role("checkbox")
        for box in await boxes.all():
            await box.uncheck()
        await expect(count).to_have_text("0 / 4")
        await expect(save).to_be_disabled()
        await boxes.nth(1).check()
        await expect(save).to_be_enabled()
        await expect(count).to_have_text("1 / 4")
        await drawer.locator(".tolerance .plus").click()
        await drawer.locator(".tolerance .plus").click()
        await expect(drawer.locator(".tolerance")).to_contain_text("De 16 °C à 18 °C")
        await fits(panel)
        await page.screenshot(path=tmp_path / "adaptive-group.png")
        await drawer.get_by_role("button", name="Enregistrer", exact=True).click()
        await expect(drawer).to_have_count(0)
        await expect(save).to_be_hidden()
        other["evening"].update(temperature=17, tolerance=1)
        assert manager.config == changed
        assert not errors
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("webkit", 320), ("chromium", 1280)])
async def test_copy_profile_style(climate_server, monkeypatch, tmp_path, engine, width):
    """Only copy the style of same-name profiles, even if the source hasn't changed."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)
    style = {"icon": "mdi:book", "color": "#9740bc"}
    rooms[0]["profiles"]["idle"].update(**style)
    other = rooms[1]["profiles"]
    other["idle"]["name"] = "Détente"
    other["reading"] = dict(other["idle"], name="ÉCO", temperature=19, color="#ab1111")
    rooms[2]["profiles"]["idle"]["name"] = "Eco"
    rooms[3]["profiles"]["idle"]["name"] = "Éco nuit"
    await manager.replace(0, {"rooms": rooms, "common_rules": []})
    original = deepcopy(manager.config)
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 740},
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
        )
        page.set_default_timeout(8000)
        panel = await open_panel(page, hass, url, path="/rooms/room_0")
        drawer = panel.locator(".drawer")
        edit = panel.locator(".profile").get_by_role("button", name=re.compile("^Éco"))
        close = drawer.get_by_role("button", name="Fermer", exact=True)
        save = panel.get_by_role("button", name="Enregistrer", exact=True)
        copy = drawer.get_by_role("button", name="Appliquer aux 4 autres pièces")
        undo = drawer.get_by_role("button", name="Annuler la copie")
        await edit.click()
        await expect(copy).to_be_in_viewport()
        await page.screenshot(path=tmp_path / "copy.png")
        await copy.click()
        await undo.click()
        await close.click()
        await expect(save).to_be_hidden()
        await edit.click()
        await copy.click()
        name = drawer.get_by_role("textbox", name="Nom du profil")
        await name.fill("Lecture")
        await expect(drawer.locator(".profile-copy")).to_be_hidden()
        await name.fill("Détente")
        await expect(
            drawer.get_by_role("button", name="Appliquer à l’autre pièce")
        ).to_be_visible()
        await name.fill("Éco")
        await copy.click()
        await expect(undo).to_be_visible()
        await page.screenshot(path=tmp_path / "copy-active.png")
        assert await drawer.locator(".detail").evaluate(
            "n => n.scrollWidth <= n.clientWidth"
        )
        await close.click()
        await expect(save).to_be_visible()
        assert manager.config == original
        expected = deepcopy(original)
        expected["rooms"][1]["profiles"]["reading"].update(**style)
        for room in expected["rooms"][4:]:
            room["profiles"]["idle"].update(**style)
        assert await panel.evaluate("el => el.config") == expected
        await save.click()
        await expect(save).to_be_hidden()
        assert manager.config == expected

        # A newly created profile copies its final style, including edits made
        # after opting in. The other room keeps its own setpoint.
        await panel.get_by_role("button", name="Créer un profil").click()
        await name.fill("Détente")
        await drawer.get_by_role("button", name="Appliquer à l’autre pièce").click()
        await drawer.locator(".profile-style ha-color-picker").evaluate(
            """el=>el.dispatchEvent(new CustomEvent('value-changed',
                {detail:{value:'#ac4073'}, bubbles:true, composed:true}))"""
        )
        await close.click()
        draft = await panel.evaluate("el => el.config.rooms")
        created = draft[0]["profiles"]["detente"]
        assert created["color"] == "#ac4073"
        assert draft[1]["profiles"]["idle"] == {
            **original["rooms"][1]["profiles"]["idle"],
            "icon": created["icon"],
            "color": created["color"],
        }
        assert draft[2:] == expected["rooms"][2:]
        assert manager.config == expected
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 390)])
async def test_room_profile(climate_server, monkeypatch, tmp_path, engine, width):
    """Show the live profile and keep its settings separate from manual orders."""
    from custom_components.climate_manager import controller

    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:2]
    clock = Mock(wraps=controller.dt_util)
    now = (controller.dt_util.now() + timedelta(days=1)).replace(
        hour=14, minute=35, second=0, microsecond=0
    )
    clock.now.return_value = now
    monkeypatch.setattr(controller, "dt_util", clock)
    monkeypatch.setattr(
        manager.learning,
        "comfort_estimate",
        lambda r, *_: (
            ComfortEstimate(cold=0.6)
            if r["id"] == "room_0"
            else ComfortEstimate(solar=0.6)
        ),
    )
    for i, room in enumerate(rooms):
        room.update(name=["Séjour", "Bureau"][i], rules=[])
        room["profiles"]["home"].update(temperature=20.5, tolerance=0.5)
        room["plans"][0]["week"] = [
            [
                {"start": 0, "end": 600, "target": "night"},
                {"start": 600, "end": 1440, "target": "home"},
            ]
            for _ in range(7)
        ]
        hass.states.async_set(
            room["climate"],
            "heat",
            dict(
                temperature=20.5,
                current_temperature=20.4,
                current_humidity=58,
                hvac_action="heating" if not i else "idle",
                hvac_modes=["heat", "off"],
                supported_features=1,
                target_temp_step=0.5,
            ),
        )

    async def echo(call):
        entity = call.data["entity_id"]
        hass.states.async_set(
            entity,
            "heat",
            dict(
                hass.states.get(entity).attributes, temperature=call.data["temperature"]
            ),
            context=call.context,
        )

    hass.services.async_register("climate", "set_temperature", echo)
    rooms[0]["profiles"]["away"]["temperature"] = 19
    hass.states.async_set("input_boolean.away", "off")
    away = {
        "nom": "Absence",
        "conditions": [
            {"condition": "state", "entity_id": "input_boolean.away", "state": "on"}
        ],
        "targets": {"room_0": "away"},
    }
    await manager.replace(0, {"rooms": rooms, "common_rules": [away]})
    for minute in [5, 10, 15, 20]:
        clock.now.return_value = now + timedelta(minutes=minute)
        await manager.ctrl.async_recalculate()
        await hass.async_block_till_done()
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 844},
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
        )
        await page.clock.set_fixed_time(clock.now.return_value)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        panel = await open_panel(page, hass, url)
        cards = panel.locator("ha-card.compact")
        bureau = await open_room(panel, cards.last)
        await expect(bureau.locator(".comfort-reason")).to_have_text(
            "−0,5 °C grâce au soleil"
        )
        await expect(bureau.locator(".comfort-scale strong")).to_have_text(
            ["20 °C", "21 °C"]
        )
        await expect(bureau.locator(".setpoint strong")).to_have_text("20 °C")
        await expect(bureau.locator(".activity")).to_have_text("Au repos")
        await page.screenshot(path=tmp_path / "sun.png", animations="disabled")
        await page.keyboard.press("Escape")
        await expect(bureau).to_have_count(0)
        detail = await open_room(panel, cards.first)
        await expect(detail.locator(".comfort-reason")).to_have_text(
            "+0,5 °C en raison du froid extérieur"
        )
        await expect(detail.locator(".comfort-scale strong")).to_have_text(
            ["20 °C", "21 °C"]
        )
        await expect(detail.locator(".setpoint strong")).to_have_text("21 °C")
        await expect(detail.locator(".temperature-wave.heating")).to_be_visible()
        await expect(detail.locator(".timeline")).to_be_visible()
        await page.screenshot(path=tmp_path / "cold.png", animations="disabled")
        await expect(detail.locator(".edit-comfort, .temperature-wheel")).to_have_count(
            0
        )
        pill = detail.locator(".source .profile-label")
        await expect(pill).to_have_text("Confort")
        await expect(pill.locator("ha-icon").last).to_have_js_property(
            "icon", "mdi:information-outline"
        )
        await pill.click()
        await expect(
            detail.locator(".origin .row").filter(has_text="Cible du profil")
        ).to_contain_text("20,5 °C")
        limits = detail.locator(".origin .row").filter(has_text="Plage du profil")
        await expect(limits).to_be_visible()
        await expect(limits).to_contain_text("20 °C à 21 °C")
        await pill.click()
        await expect(limits).to_be_hidden()
        # A manual order may exceed the profile range. The profile remains read-only.
        plus = detail.get_by_role("button", name="Augmenter la consigne · Séjour")
        mode = detail.locator("ha-switch")
        await plus.click()
        await expect(mode).to_have_js_property("checked", False)
        await expect(detail.locator(".setpoint strong")).to_have_text("21,5 °C")
        await expect(pill).to_have_text("Confort en pause")
        await expect(detail.locator(".source .next")).to_have_text(
            "Plage en Auto · 20 °C à 21 °C"
        )
        await expect(detail.locator(".comfort-scale")).to_have_count(0)
        await expect(detail.locator(".day-heading")).to_contain_text(
            "Planning en pause"
        )
        await expect(detail.locator(".day-bands.suspended")).to_be_visible()
        await page.screenshot(path=tmp_path / "paused.png", animations="disabled")
        # Let the controller's 1–2 second delay between valve orders elapse.
        clock.now.return_value += timedelta(seconds=3)
        await mode.click()
        await expect(mode).to_have_js_property("checked", True)
        await expect(pill).to_have_text("Confort")
        await expect(detail.locator(".setpoint strong")).to_have_text("20,5 °C")
        await expect(detail.locator(".comfort-reason")).to_have_count(0)
        scale = detail.locator(".comfort-scale")
        await expect(scale.locator("strong")).to_have_text(["20 °C", "21 °C"])
        # Without a reason between the labels, both stay under their own tick.
        assert await scale.evaluate("""scale => {
            const track = scale.querySelector(".comfort-track").getBoundingClientRect();
            return [...scale.querySelectorAll("strong")].every((label, i) => {
                const box = label.getBoundingClientRect();
                return Math.abs(box.left + box.width / 2 - (i ? track.right : track.left)) < 1;
            });
        }""")
        await expect(detail.locator(".valve")).to_be_hidden()
        await page.screenshot(path=tmp_path / "center.png", animations="disabled")

        # A rule using a profile keeps its own name outside the pill.
        clock.now.return_value += timedelta(seconds=3)
        hass.states.async_set("input_boolean.away", "on")
        await hass.async_block_till_done()
        await expect(pill).to_have_text("Profil Absent")
        await expect(detail.locator(".source .next")).to_have_text("Règle « Absence »")
        await expect(detail.locator(".setpoint strong")).to_have_text("19 °C")
        await expect(detail.locator(".valve")).to_be_hidden()
        await page.screenshot(path=tmp_path / "away.png", animations="disabled")
        await plus.click()
        await expect(mode).to_have_js_property("checked", False)
        await expect(pill).to_have_text("Absent en pause")
        await expect(detail.locator(".source .next")).to_have_text("En Auto · 19 °C")
        await expect(detail.locator(".setpoint strong")).to_have_text("19,5 °C")
        assert manager.revision == 1
        assert manager.config["rooms"][0]["profiles"]["away"]["temperature"] == 19
        assert manager.config["rooms"][0]["profiles"]["home"]["tolerance"] == 0.5
        await detail.get_by_role("button", name="Réglages et planning").click()
        await (
            panel.locator(".profile")
            .get_by_role("button", name=re.compile("^Confort"))
            .click()
        )
        await expect(panel.locator(".drawer .tolerance")).to_contain_text(
            "De 20 °C à 21 °C"
        )
        assert manager.ctrl.status["room_0"]["manual"]
        assert not errors
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 402)])
async def test_room_wave(climate_server, monkeypatch, tmp_path, engine, width):
    """The native room sheet adapts to a changing day, a hold and a constant day."""
    from custom_components.climate_manager import controller

    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    # Keep HA's deadlines in the future and use a different browser time zone.
    now = (controller.dt_util.now() + timedelta(days=1)).replace(
        hour=10, minute=55, second=0, microsecond=0
    )
    clock = Mock(wraps=controller.dt_util)
    clock.now.return_value = now
    monkeypatch.setattr(controller, "dt_util", clock)
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:2]
    for r, name in zip(rooms, ["Séjour", "Chambre principale"], strict=True):
        r.update(name=name, rules=[])
        r["profiles"]["home"]["temperature"] = 20.5
        r["profiles"]["idle"]["temperature"] = 18.5
        r["plans"][0]["week"] = [
            [{"start": 0, "end": 1440, "target": "home"}] for _ in range(7)
        ]
        attrs = dict(
            hass.states.get(r["climate"]).attributes,
            temperature=20.5,
            current_temperature=20.7,
            current_humidity=57,
            target_temp_step=0.5,
            hvac_action="heating",
        )
        hass.states.async_set(r["climate"], "heat", attrs)
    rooms[0]["plans"][0]["week"] = [
        [
            {"start": 0, "end": 390, "target": "night"},
            {"start": 390, "end": 720, "target": "home"},
            {"start": 720, "end": 1050, "target": "idle"},
            {"start": 1050, "end": 1320, "target": "home"},
            {"start": 1320, "end": 1440, "target": "night"},
        ]
        for _ in range(7)
    ]
    await manager.replace(0, {**manager.config, "rooms": rooms})
    await hass.async_block_till_done()
    calls = asyncio.Queue()
    hass.services.async_register("climate", "set_temperature", calls.put)
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 874},
            timezone_id="America/Los_Angeles",
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
        )
        await page.clock.set_fixed_time(now)
        page.set_default_timeout(7000)
        panel = await open_panel(page, hass, url)
        cards = panel.locator("ha-card.compact")
        detail = await open_room(panel, cards.first)
        await expect(detail.locator(".measurements")).to_contain_text("20,7 °C")
        await expect(detail.locator(".humidity")).to_have_text("57 %")
        await expect(detail.locator(".temperature-wave.heating")).to_be_visible()
        await expect(detail.locator(".activity")).to_have_text("En chauffe")
        await expect(detail.locator(".day-heading strong")).to_have_text("Aujourd’hui")
        await expect(detail.locator(".room-day time")).to_have_text("10:55")
        await expect(detail.locator(".source")).to_contain_text("Jusqu’à 12:00")
        await expect(
            detail.get_by_role("button", name="Analyse", exact=True)
        ).to_be_in_viewport(ratio=0.95)
        transition = detail.locator(".transition")
        await expect(transition).to_contain_text("18,5 °C")
        await page.screenshot(path=tmp_path / "scheduled.png")
        bands = detail.locator(".day-bands .planned")
        await expect(bands).to_have_count(4)
        await expect(bands.first).to_have_accessible_name(re.compile("10:55 – 12:00"))
        await bands.nth(2).click()
        await expect(transition).to_contain_text("17:30 – 22:00")
        await expect(transition).to_contain_text("Consigne prévue")
        await expect(transition).to_contain_text("20,5 °C")
        await bands.nth(2).click()
        await expect(transition).to_contain_text("Ensuite")
        await detail.locator(".source").click()
        await expect(detail.locator(".origin .row").first).to_contain_text("Planning")
        await detail.locator(".source").click()
        assert calls.empty()
        target = detail.locator(".setpoint .reading")
        await detail.locator(".setpoint ha-icon-button").last.click()
        await expect(detail.locator(".sliding")).to_have_count(0)
        call = await asyncio.wait_for(calls.get(), 5)
        assert call.data["temperature"] == 21
        await expect(detail.locator(".day-heading")).to_contain_text(
            "Planning en pause"
        )
        await expect(detail.locator(".day-bands.suspended")).to_be_visible()
        await expect(transition).to_contain_text("Prévu")
        await expect(detail.locator(".valve")).to_have_text("Vanne à 20,5 °C")
        hass.states.async_set(
            rooms[0]["climate"],
            "heat",
            dict(hass.states.get(rooms[0]["climate"]).attributes, temperature=21),
            context=call.context,
        )
        await expect(detail.locator(".valve")).to_be_hidden()
        await expect(target).to_have_text("21 °C")
        await page.screenshot(path=tmp_path / "manual.png")
        await page.keyboard.press("Escape")
        await open_room(panel, cards.last)
        await expect(detail.locator(".timeline")).to_have_count(0)
        await expect(detail.get_by_text("Aujourd’hui", exact=True)).to_have_count(0)
        await expect(detail.locator(".source")).to_contain_text(
            "Aucun changement prévu"
        )
        await expect(
            detail.get_by_role("button", name="Analyse", exact=True)
        ).to_be_in_viewport(ratio=0.95)
        if width < 600:
            # Raw mouse coordinates must be measured after HA finishes sliding in.
            await expect(
                detail.locator("ha-bottom-sheet dialog.open:not(.show)")
            ).to_be_visible()
        await page.screenshot(path=tmp_path / "constant.png")
        box = await target.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        await page.mouse.move(x, y)
        await page.mouse.down()
        await page.mouse.move(x - 48, y, steps=4)
        await expect(detail.locator(".sliding")).to_be_visible()
        await page.mouse.move(x, y)
        await page.mouse.up()
        await expect(target).to_have_text("20,5 °C")
        await expect(detail.locator(".sliding")).to_have_count(0)
        await expect(detail.locator("ha-switch")).to_have_js_property("checked", True)
        assert calls.empty()
        await browser.close()


@pytest.mark.asyncio
async def test_household_tablet_back(climate_server, monkeypatch, tmp_path):
    """Keep HA's native back button and return destination across both tabs."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    await entry.runtime_data.replace(
        0, {"rooms": setup_rooms(hass)[:1], "common_rules": []}
    )
    async with async_playwright() as pw:
        browser = await pw.webkit.launch(executable_path=os.getenv("WEBKIT_PATH"))
        page = await browser.new_page(
            viewport={"width": 1180, "height": 820},
            is_mobile=True,
            has_touch=True,
            service_workers="block",
        )
        panel = await open_panel(page, hass, url, group="system-users")
        # Enter from a real HA page so Home Assistant sets its own history state.
        await page.goto(url + "/profile", wait_until="domcontentloaded")
        link = page.locator('ha-sidebar a[href="/climate-manager"]')
        # A full navigation boots HA again. Allow the same startup time as open_panel.
        await expect(link).to_be_visible(timeout=15000)
        origin = page.url
        await link.tap()
        back = panel.locator("hass-tabs-subpage ha-icon-button-arrow-prev")
        await expect(back).to_be_in_viewport(ratio=1)
        await page.screenshot(path=tmp_path / "tablet-overview.png")
        await panel.locator('nav a[href="/climate-manager/analysis"]').tap()
        await expect(panel.locator(".heat-view .heat-row")).to_have_count(1)
        await page.set_viewport_size({"width": 820, "height": 1180})
        await expect(back).to_be_in_viewport(ratio=1)
        await page.screenshot(path=tmp_path / "tablet-analysis.png")
        await back.tap()
        await expect(page).to_have_url(origin)
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 390)])
async def test_household_overview(climate_server, monkeypatch, engine, width):
    """Direct links, live updates and room controls use a real non-admin session."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:1]
    rooms[0].update(temperature_sensor="sensor.wall")
    climate = rooms[0]["climate"]
    hass.states.async_set(
        climate, "heat", dict(hass.states.get(climate).attributes, temperature=19)
    )
    hass.states.async_set("sensor.wall", "20.5", {"unit_of_measurement": "°C"})
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
        )
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        panel = await open_panel(page, hass, url, group="system-users", path="/config")

        async def household_tabs():
            await expect(
                panel.locator('nav a[href^="/climate-manager/"]')
            ).to_have_count(2)
            for path in ("overview", "analysis"):
                await expect(
                    panel.locator(f'nav a[href="/climate-manager/{path}"]')
                ).to_be_visible()
            await expect(
                panel.get_by_role("button", name="Réglages et planning")
            ).to_have_count(0)

        await expect(page).to_have_url(url + "/climate-manager/overview")
        await expect(panel.get_by_text("Aucune pièce disponible")).to_be_visible()
        await household_tabs()
        await manager.replace(0, {**manager.config, "rooms": rooms})
        await hass.async_block_till_done()
        calls = asyncio.Queue()
        hass.services.async_register("climate", "set_temperature", calls.put)
        card = panel.locator("ha-card.compact")
        await expect(card.locator(".measurements strong")).to_have_text("20,5 °C")
        await expect(card.locator(".reason")).to_have_text("Séchage")
        detail = await open_room(panel, card)
        await household_tabs()
        await expect(detail.locator(".timeline")).to_have_count(0)
        await expect(detail.get_by_text("Aujourd’hui", exact=True)).to_have_count(0)
        await expect(detail.locator(".source")).to_contain_text(
            "Aucun changement prévu"
        )
        await detail.get_by_role("button", name="Analyse").click()
        await expect(page).to_have_url(url + "/climate-manager/analysis/room_0")
        await expect(panel.locator(".keys")).to_contain_text("Consigne")
        await expect(panel.locator(".thermal-room")).to_be_visible()
        await expect(panel.locator(".thermal footer ha-button")).to_have_text("Détails")
        await expect(panel.locator(".checks")).to_have_count(0)
        await panel.get_by_role("button", name="Détail de la décision").click()
        await expect(panel.locator(".decision-result")).to_be_visible()
        await expect(panel.locator(".drawer .checks")).to_have_count(0)
        await panel.locator(".drawer").get_by_role("button", name="Fermer").click()
        await panel.get_by_role(
            "button", name=re.compile("Revenir à la dernière mesure")
        ).click()
        await panel.locator("button.thermal-heating").click()
        await manager.ctrl.async_mode(rooms[0]["id"], True)
        await expect(panel.locator(".explanation h2")).to_have_text("Pilotage manuel")
        await expect(panel.locator("button.thermal-heating")).to_have_attribute(
            "aria-expanded", "true"
        )
        await manager.ctrl.async_mode(rooms[0]["id"], False)
        await (
            panel.locator(".room-heading")
            .get_by_role("button", name="Toutes les pièces")
            .click()
        )
        await expect(panel.locator(".heat-view .heat-row")).to_have_count(1)
        await panel.locator('nav a[href="/climate-manager/overview"]').click()
        await fits(panel, editing=False)
        for path in ("rooms/room_0", "schedules/room_0", "config"):
            await panel.evaluate(
                """(el, path) => {
                history.pushState(null, "", "/climate-manager/" + path);
                window.dispatchEvent(new CustomEvent("location-changed"));
            }""",
                path,
            )
            await expect(page).to_have_url(url + "/climate-manager/overview")
            await expect(card).to_be_visible()
        await page.set_viewport_size(
            {"width": 390 if width > 600 else 1280, "height": 812}
        )
        await expect(panel).to_have_js_property("narrow", width > 600)
        await household_tabs()
        await fits(panel, editing=False)
        mode = card.locator(".mode")
        await mode.click()
        await expect(mode).not_to_be_checked()
        await open_room(panel, card)
        await expect(detail.locator(".source")).to_contain_text("Planning en pause")
        await expect(detail.locator(".timeline")).to_have_count(0)
        await page.keyboard.press("Escape")
        await mode.click()
        await expect(mode).to_be_checked()
        await household_tabs()
        await card.get_by_role(
            "button", name="Augmenter la consigne · Bureau 0"
        ).click()
        call = await asyncio.wait_for(calls.get(), 5)
        assert call.context.user_id and call.data == {
            "entity_id": rooms[0]["climate"],
            "temperature": 19.5,
        }
        await expect(mode).not_to_be_checked()
        assert not errors
        await browser.close()


@pytest.mark.asyncio
async def test_read_only_overview(climate_server, monkeypatch):
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:1]
    rooms[0]["plans"][0]["week"] = [
        [
            {"start": 0, "end": 420, "target": "night"},
            {"start": 420, "end": 1440, "target": "idle"},
        ]
        for _ in range(7)
    ]
    await manager.replace(0, {**manager.config, "rooms": rooms})
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = await browser.new_page(service_workers="block")
        panel = await open_panel(
            page, hass, url, group="system-read-only", path="/schedules/room_0"
        )
        await expect(page).to_have_url(url + "/climate-manager/overview")
        await expect(panel.locator(".setpoint strong")).to_have_text("19 °C")
        await expect(panel.locator(".mode")).to_have_js_property("disabled", True)
        await expect(panel.locator(".adjustable")).to_have_count(0)
        await expect(panel.locator(".setpoint .reading")).to_have_js_property(
            "onpointerdown", None
        )
        detail = await open_room(panel, panel.locator(".compact"))
        await expect(detail.locator("ha-switch")).to_have_js_property("disabled", True)
        await expect(detail.locator(".adjustable")).to_have_count(0)
        # Household accounts get only the resolved slots. The active rule wins.
        await expect(detail.locator(".source")).not_to_contain_text("Jusqu’à")
        await detail.locator(".day-bands button").last.click()
        await expect(detail.locator(".transition")).to_contain_text("Éco")
        await expect(detail.locator(".transition")).to_contain_text("18 °C")
        await expect(detail.locator(".setpoint strong")).to_have_text("19 °C")
        await expect(
            detail.locator(".room-tools ha-icon-button").get_by_role("button")
        ).to_have_accessible_name("Analyse")
        await detail.get_by_role("button", name="Analyse").click()
        await expect(panel.locator(".thermal-room")).to_be_visible()
        await page.reload(wait_until="domcontentloaded")
        await expect(panel.locator(".thermal-room")).to_be_visible()
        await panel.locator(".thermal").get_by_role("button", name="Détails").click()
        await expect(panel.locator(".thermal-diagnostics")).to_be_visible()
        await expect(panel.locator(".drawer-actions ha-button")).to_have_count(0)
        await page.keyboard.press("Escape")
        await expect(page).to_have_url(url + "/climate-manager/analysis/room_0")
        await panel.get_by_role("button", name="Jour précédent").click()
        await expect(panel.get_by_role("button", name="Jour suivant")).to_be_enabled()
        denied = await panel.evaluate("""async el => {
            const actions = {
                mode: {room_id: 'room_0', manual: true},
                manual_temperature: {room_id: 'room_0', temperature: 20, auto_target: 19, revision: 1},
                reset_learning: {room_id: 'room_0', revision: 1},
                recalculate_learning: {room_id: 'room_0', revision: 1},
                recalculate_all_learning: {revision: 1},
                save: {config: {}, revision: 1},
                import: {yaml: ''},
                export: {},
            };
            return Promise.all(Object.entries(actions).map(([name, args]) =>
                el.call(name, args).then(() => null, error => error.code)));
        }""")
        assert denied == ["unauthorized"] * 8
        assert not manager.ctrl.status["room_0"]["manual"]
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 320)])
async def test_overview_drag(climate_server, monkeypatch, tmp_path, engine, width):
    """Only a deliberate horizontal drag previews a value and sends it on release."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    room = setup_rooms(hass)[0]
    room.update(rules=[], name="Chambre principale")
    room["profiles"]["idle"]["tolerance"] = 1
    climate = room["climate"]
    attrs = dict(
        hass.states.get(climate).attributes,
        min_temp=5,
        max_temp=19.5,
        target_temp_step=0.5,
        hvac_action="heating",
    )
    hass.states.async_set(climate, "heat", attrs)
    await manager.replace(0, {**manager.config, "rooms": [room]})
    await hass.async_block_till_done()
    calls = asyncio.Queue()
    hass.services.async_register("climate", "set_temperature", calls.put)
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            has_touch=True,
            is_mobile=width < 600,
            service_workers="block",
        )
        panel = await open_panel(page, hass, url, group="system-users")
        await page.evaluate("""() => {
            window.opened = [];
            window.addEventListener("hass-more-info", e => {
                e.stopPropagation();
                window.opened.push(e.detail.entityId);
            }, true);
        }""")
        control = panel.locator(".compact .adjustable")
        value = control.locator("strong")
        sliding = control.locator(".sliding")
        comfort = control.locator(".profile-range")
        await expect(value).to_have_text("18 °C")
        await expect(comfort).to_have_text("17° – 19°")
        # A non-admin sees the active range but cannot change the profile.
        detail = await open_room(panel, panel.locator(".compact"))
        await expect(detail.locator(".comfort-scale strong")).to_have_text(
            ["17 °C", "19 °C"]
        )
        await expect(detail.locator(".edit-comfort")).to_have_count(0)
        await page.keyboard.press("Escape")
        await expect(detail).to_have_count(0)
        await value.tap()
        assert await page.evaluate("window.opened") == [climate]
        # Two opposite taps cancel before dispatch and must never expand the wave.
        assert await control.evaluate("""el => {
            const [minus, plus] = el.querySelectorAll("ha-icon-button");
            plus.click();
            const result = [el.querySelector("strong").textContent, !!el.querySelector(".sliding")];
            minus.click();
            return result;
        }""") == ["18,5 °C", False]
        await expect(sliding).to_have_count(0)
        await expect(value).to_have_text("18 °C")
        box = await control.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        await page.mouse.move(x, y)
        await page.mouse.down()
        await page.mouse.move(x + 2, y + 22)
        await page.mouse.up()
        await expect(sliding).to_have_count(0)
        await expect(value).to_have_text("18 °C")
        await page.mouse.move(x, y)
        await page.mouse.down()
        await page.mouse.move(x - box["width"] / 3, y)
        await expect(sliding).to_be_visible()
        await expect(comfort).to_be_hidden()
        await page.mouse.move(x, y)
        await page.mouse.up()
        await expect(value).to_have_text("18 °C")
        await expect(sliding).to_have_count(0)
        await expect(comfort).to_be_visible()
        await page.mouse.down()
        await page.mouse.move(x + box["width"] / 3, y, steps=4)
        await expect(sliding).to_be_visible()
        await expect(value).to_have_text("19,5 °C")
        # A live measurement must not overwrite the preview or lose the command.
        hass.states.async_set(climate, "heat", {**attrs, "current_temperature": 20.3})
        await expect(panel.locator(".compact .measurements")).to_have_text("20,3 °C")
        await expect(value).to_have_text("19,5 °C")
        await page.wait_for_timeout(450)
        await page.screenshot(path=tmp_path / "drag.png")
        assert calls.empty()
        await page.mouse.up()
        await expect(sliding).to_have_count(0)
        call = await asyncio.wait_for(calls.get(), 5)
        assert call.data == {"entity_id": climate, "temperature": 19.5}
        await expect(panel.locator(".mode")).not_to_be_checked()
        await expect(comfort).to_have_count(0)
        assert await page.evaluate("window.opened") == [climate]
        assert calls.empty()
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 320)])
async def test_manual_temperature_and_humidity(
    climate_server, monkeypatch, engine, width
):
    """Use a real HA device registry, service call and delayed valve feedback."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "valve")}
    )
    registry = er.async_get(hass)
    climate, sensor = (
        registry.async_get_or_create(
            domain, "test", "valve", device_id=device.id
        ).entity_id
        for domain in ("climate", "sensor")
    )
    air_sensor = registry.async_get_or_create(
        "sensor", "test", "air", device_id=device.id
    ).entity_id
    degrees = {
        "device_class": "temperature",
        "unit_of_measurement": "°C",
        "friendly_name": "Sonde du séjour",
    }
    hass.states.async_set(air_sensor, "20.7", degrees)
    probe = {
        "device_class": "humidity",
        "unit_of_measurement": "%",
        "friendly_name": "Hygromètre du séjour",
    }
    hass.states.async_set(sensor, "42", probe)
    attrs = {
        "temperature": 18,
        "current_temperature": 21.9,
        "current_humidity": 48,
        "min_temp": 5,
        "max_temp": 19,
        "target_temp_step": 0.5,
        "hvac_modes": ["heat", "off"],
        "supported_features": 1,
    }
    hass.states.async_set(climate, "heat", attrs)
    rooms = setup_rooms(hass)[:3]
    rooms[0].update(name="Séjour", climate=climate, rules=[])
    # Keep the unrelated third valve on target while capturing manual calls.
    third = hass.states.get(rooms[2]["climate"])
    hass.states.async_set(
        third.entity_id, "heat", dict(third.attributes, temperature=19)
    )
    await manager.replace(0, {**manager.config, "rooms": rooms})
    await hass.async_block_till_done()
    calls = asyncio.Queue()

    async def capture(call):
        # The second valve deliberately stays at 18 °C. On a slow browser its
        # automatic 19 °C retry can arrive while we exercise the first valve.
        if call.context.user_id is None and call.data == {
            "entity_id": rooms[1]["climate"],
            "temperature": 19,
        }:
            return
        await calls.put(call)

    hass.services.async_register("climate", "set_temperature", capture)
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
            color_scheme="dark" if width < 600 else "light",
        )
        panel = await open_panel(page, hass, url)
        cards = panel.locator("ha-card.compact")
        card = cards.first
        plus = card.get_by_role("button", name="Augmenter la consigne · Séjour")
        minus = card.get_by_role("button", name="Diminuer la consigne · Séjour")
        value = card.locator(".setpoint strong")
        await expect(card.locator(".mode")).to_be_checked()
        await expect(card.locator(".reason")).to_have_text("Éco")
        await expect(card.get_by_text("Consigne", exact=True)).to_have_count(0)
        await expect(cards.nth(1).locator(".adjustable")).to_be_visible()
        await expect(cards.nth(1).locator(".reason")).to_have_text("Écart de consigne")
        await expect(card.locator(".humidity")).to_have_count(0)
        await expect(plus).to_be_enabled()
        await fits(panel, editing=False)
        height = (await card.bounding_box())["height"]
        # A unique probe takes precedence over the built-in reading. Both
        # actions use the native HA dialog even when the thermostat differs.
        air = card.get_by_role("button", name="Température mesurée · 20,7 °C")
        if width < 600:
            await air.tap()
        else:
            color = await air.evaluate("el => getComputedStyle(el).color")
            await air.hover()
            await expect(air).to_have_css("color", color)
            await expect(air).to_have_css("text-decoration-line", "none")
            await air.click()
        native = page.locator("ha-more-info-dialog")
        await expect(page.get_by_role("dialog")).to_be_visible()
        await expect(native).to_have_js_property("_entityId", air_sensor)
        await page.keyboard.press("Escape")
        await expect(page.get_by_role("dialog")).to_be_hidden()
        detail = await open_room(panel, card)
        wet = detail.locator(".humidity")
        await expect(wet).to_have_text("42 %")
        await wet.click()
        await expect(detail).to_have_count(0)
        await expect(page.get_by_role("dialog")).to_be_visible()
        await expect(native).to_have_js_property("_entityId", sensor)
        await page.keyboard.press("Escape")
        await expect(page.get_by_role("dialog")).to_be_hidden()

        # The setpoint always opens the thermostat, including in Auto.
        await card.get_by_role("button", name="Consigne calculée · 18 °C").press(
            "Enter"
        )
        dialog = page.locator("ha-more-info-dialog more-info-climate")
        await expect(dialog).to_be_visible()
        assert await dialog.evaluate("el => el.stateObj.entity_id") == climate
        await page.keyboard.press("Escape")
        await expect(dialog).to_be_hidden()
        # Hand off to HA's thermostat dialog without leaving the room sheet behind.
        detail = await open_room(panel, card)
        await detail.locator(".setpoint .reading").click()
        await expect(dialog).to_be_visible()
        await expect(detail).to_have_count(0)
        assert await dialog.evaluate("el => el.stateObj.entity_id") == climate
        await page.keyboard.press("Escape")
        await expect(page.get_by_role("dialog")).to_have_count(0)
        # Capture subsequent requests before the frontend opens another modal.
        await page.evaluate("""() => {
            window.openedEntities = [];
            window.addEventListener("hass-more-info", e => {
                e.stopPropagation();
                window.openedEntities.push(e.detail.entityId);
            }, true);
        }""")
        detail = await open_room(panel, cards.nth(1))
        await expect(detail.locator(".source .profile-label")).to_have_text("Séchage")
        await expect(detail.locator(".valve")).to_have_text("Vanne à 18 °C")
        await detail.locator(".valve").click()
        await page.keyboard.press("Escape")
        assert await page.evaluate("window.openedEntities") == [rooms[1]["climate"]]
        assert calls.empty()
        # Zero is valid. Thermostat attributes have no separate native dialog.
        await open_room(panel, card)
        hass.states.async_set(sensor, "0", probe)
        await expect(wet).to_have_text("0 %")
        await wet.click()
        assert await page.evaluate("window.openedEntities.at(-1)") == sensor
        hass.states.async_set(sensor, "unavailable", probe)
        hass.states.async_set(air_sensor, "unknown", degrees)
        await expect(wet).to_have_text("48 %")
        await expect(wet).to_be_disabled()
        await expect(
            card.get_by_role("button", name="Température mesurée · 21,9 °C")
        ).to_be_disabled()
        attrs.pop("current_humidity")
        hass.states.async_set(climate, "heat", attrs)
        await expect(wet).to_be_hidden()
        await page.keyboard.press("Escape")
        await expect(detail).to_have_count(0)
        assert (await card.bounding_box())["height"] == height

        # Returning to the scheduled target before dispatch must leave Auto on.
        await card.locator(".adjustable").evaluate("""el => {
            const [minus, plus] = el.querySelectorAll("ha-icon-button");
            plus.click();
            minus.click();
        }""")
        await expect(value).to_have_text("18 °C")
        await page.wait_for_timeout(450)
        assert calls.empty()
        await expect(card.locator(".mode")).to_be_checked()
        await plus.dblclick()
        await expect(value).to_have_text("19 °C")
        await expect(plus).to_be_disabled()
        await expect(minus).to_be_disabled()
        call = await asyncio.wait_for(calls.get(), 5)
        assert call.context.user_id and call.data == {
            "entity_id": climate,
            "temperature": 19,
        }
        await expect(card.locator(".mode")).not_to_be_checked()
        await open_room(panel, card)
        await expect(detail.locator(".source")).to_contain_text("Éco en pause")
        await expect(detail.locator(".timeline")).to_have_count(0)
        await expect(value).to_have_text("19 °C")
        await expect(cards.nth(1).locator(".mode")).to_be_checked()
        assert manager.config["rooms"][0]["profiles"]["idle"]["temperature"] == 18
        valve = detail.locator(".valve")
        await expect(valve).to_be_visible()
        await expect(valve).to_have_text("Vanne à 18 °C")
        await expect(card.locator(".reason")).to_have_text("En attente")
        assert (await card.bounding_box())["height"] == height
        room_dialog = await detail.element_handle()
        hass.states.async_set(
            climate, "heat", dict(attrs, temperature=19), context=call.context
        )
        await expect(
            detail.locator(".setpoint ha-icon-button").first
        ).to_have_js_property("disabled", False)
        await expect(valve).to_be_hidden()
        assert await room_dialog.evaluate(
            "el => el.isConnected && (el.open || el.matches('ha-card.drawer'))"
        )
        await page.keyboard.press("Escape")
        await expect(minus).to_be_enabled()
        await expect(plus).to_be_disabled()
        await expect(card.locator(".reason")).to_have_text("Manuel")
        assert await page.evaluate("window.openedEntities.length") == 2
        await value.click()
        assert await page.evaluate("window.openedEntities.at(-1)") == climate
        if width < 600:
            await minus.tap()
        else:
            await minus.click()
        await expect(value).to_have_text("18,5 °C")
        await expect(plus).to_be_disabled()
        assert (await asyncio.wait_for(calls.get(), 5)).data["temperature"] == 18.5
        hass.states.async_set(climate, "heat", dict(attrs, temperature=18.5))
        await expect(plus).to_be_enabled()
        assert manager.revision == 1 and manager.ctrl.status[rooms[0]["id"]]["manual"]
        hass.states.async_set(
            climate, "heat", dict(attrs, temperature=18, target_temp_step=1)
        )
        await expect(value).to_have_text("18 °C")
        # A change in the other direction before dispatch cancels the order.
        assert (
            await card.locator(".adjustable").evaluate("""el => {
            const [minus, plus] = el.querySelectorAll("ha-icon-button");
            plus.click();
            const raised = el.querySelector("strong").textContent;
            minus.click();
            return raised;
        }""")
            == "19 °C"
        )
        await expect(value).to_have_text("18 °C")
        hass.states.async_set(climate, "heat", dict(attrs, temperature=5.5))
        await expect(minus).to_be_disabled()
        await expect(plus).to_be_enabled()
        hass.states.async_set(rooms[2]["climate"], "unavailable")
        unavailable = cards.nth(2)
        await expect(unavailable.locator(".reason")).to_have_text("Vanne hors ligne")
        await open_room(panel, unavailable)
        await expect(detail.locator("ha-alert")).to_contain_text("indisponible")
        await expect(detail.locator(".valve")).to_be_hidden()
        await page.keyboard.press("Escape")
        await expect(unavailable.locator(".setpoint")).to_have_text("19 °C")
        await expect(unavailable.locator(".adjustable")).to_have_count(0)
        await expect(unavailable.locator(".measurements button").first).to_be_disabled()
        # The second valve still reports 18, but the displayed Auto target is
        # 19. A late echo of 19 must not replace the requested 18.5.
        second = cards.nth(1)
        lower = second.get_by_role("button", name="Diminuer la consigne · Bureau 1")
        await lower.click()
        call = await asyncio.wait_for(calls.get(), 5)
        climate2 = rooms[1]["climate"]
        assert call.data == {"entity_id": climate2, "temperature": 18.5}
        await expect(second.locator(".mode")).not_to_be_checked()
        attrs2 = hass.states.get(climate2).attributes
        hass.states.async_set(climate2, "heat", dict(attrs2, temperature=19))
        await hass.async_block_till_done()
        await expect(lower).to_be_disabled()
        await expect(second.locator(".setpoint strong")).to_have_text("18,5 °C")
        await open_room(panel, second)
        await expect(detail.locator(".valve")).to_have_text("Vanne à 19 °C")
        hass.states.async_set(climate2, "heat", dict(attrs2, temperature=18.5))
        await expect(detail.locator(".valve")).to_be_hidden()
        await page.keyboard.press("Escape")
        await expect(lower).to_be_enabled()
        await expect(second.locator(".reason")).to_have_text("Manuel")
        await manager.ctrl.async_enable(False)
        await expect(card.locator(".adjustable")).to_have_count(0)
        assert calls.empty()
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 390)])
async def test_measurement_settings(climate_server, monkeypatch, engine, width):
    """Keep ambiguous readings passive until an explicit sensor has been chosen."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "room")}
    )
    registry = er.async_get(hass)
    climate = registry.async_get_or_create(
        "climate", "test", "room", device_id=device.id
    ).entity_id
    rooms = setup_rooms(hass)[:1]
    rooms[0].update(climate=climate, rules=[])
    hass.states.async_set(
        climate,
        "heat",
        dict(
            temperature=18,
            current_temperature=19,
            current_humidity=50,
            hvac_modes=["heat", "off"],
            supported_features=1,
        ),
    )
    for key in ("first", "second"):
        probe = registry.async_get_or_create(
            "sensor", "test", key, device_id=device.id
        ).entity_id
        hass.states.async_set(
            probe, "12", {"device_class": "temperature", "unit_of_measurement": "°C"}
        )
    air = {
        "friendly_name": "Sonde murale",
        "device_class": "temperature",
        "unit_of_measurement": "°C",
    }
    hass.states.async_set(
        "sensor.table", "19.5", {**air, "friendly_name": "Sonde table"}
    )
    received = []

    async def external(call):
        received.append((call.data["entity_id"], call.data["value"]))

    hass.services.async_register("number", "set_value", external)
    for side in ("gauche", "droite"):
        hass.states.async_set(
            "number." + side,
            "18",
            {**air, "friendly_name": "Vanne " + side, "step": 0.1},
        )
    hass.states.async_set("sensor.wall", "20.5", air)
    hass.states.async_set(
        "sensor.wet",
        "65",
        {
            "friendly_name": "Hygromètre mural",
            "device_class": "humidity",
            "unit_of_measurement": "%",
        },
    )
    await manager.replace(0, {**manager.config, "rooms": rooms})
    calls = asyncio.Queue()
    hass.services.async_register("climate", "set_temperature", calls.put)
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
        )
        page.set_default_timeout(10000)
        panel = await open_panel(page, hass, url)
        card = panel.locator("ha-card.compact")
        measured = card.locator(".measurements button").first
        await expect(measured).to_have_text("19 °C")
        await expect(measured).to_be_disabled()
        detail = await open_room(panel, card)
        wet = detail.locator(".humidity")
        await expect(wet).to_be_disabled()
        await detail.get_by_role("button", name="Réglages").click()
        await panel.get_by_role("button", name="Mesures").click()
        pickers = panel.locator(".drawer ha-entity-picker:visible")
        await expect(pickers).to_have_count(2)
        warning = panel.get_by_text("repartira de zéro", exact=False)
        await expect(warning).to_be_hidden()
        for i, label, entity in [
            (1, "Hygromètre mural", "sensor.wet"),
            (0, "Sonde murale", "sensor.wall"),
        ]:
            await select_entity(pickers.nth(i), label, mobile=width < 600)
            await expect(pickers.nth(i)).to_have_js_property("value", entity)
            await expect(warning).to_be_visible(visible=i == 0)
        await fits(panel)
        await panel.get_by_role("button", name="Fermer", exact=True).click()
        await expect(warning).to_be_visible()
        await panel.get_by_role("button", name="Enregistrer", exact=True).click()
        await expect(panel.locator('ha-button[slot="fab"]')).to_be_hidden()
        await expect(warning).to_be_hidden()
        await expect(panel.locator(".room-settings")).to_be_visible()
        await panel.locator('nav a[href="/climate-manager/overview"]').click()
        await expect(measured).to_have_text("20,5 °C")
        assert manager.config["rooms"][0]["temperature_sensor"] == "sensor.wall"
        assert manager.config["rooms"][0]["humidity_sensor"] == "sensor.wet"
        await page.evaluate("""() => {
            window.openedEntities = [];
            window.addEventListener("hass-more-info", e => {
                e.stopPropagation();
                window.openedEntities.push(e.detail.entityId);
            }, true);
        }""")
        await measured.click()
        await open_room(panel, card)
        await expect(wet).to_have_text("65 %")
        await wet.click()
        assert await page.evaluate("window.openedEntities") == [
            "sensor.wall",
            "sensor.wet",
        ]
        hass.states.async_set("sensor.wall", "21.5", air)
        await expect(measured).to_have_text("21,5 °C")
        # Clearing one field restores automatic detection independently.
        await detail.get_by_role("button", name="Réglages").click()
        await panel.get_by_role("button", name="Mesures").click()
        await pickers.first.get_by_role("button", name="Effacer").click()
        await panel.get_by_role("button", name="Fermer", exact=True).click()
        await panel.get_by_role("button", name="Enregistrer", exact=True).click()
        await expect(panel.locator('ha-button[slot="fab"]')).to_be_hidden()
        await expect(panel.locator(".room-settings")).to_be_visible()
        await panel.locator('nav a[href="/climate-manager/overview"]').click()
        await expect(measured).to_have_text("19 °C")
        await expect(measured).to_be_disabled()
        await open_room(panel, card)
        await expect(wet).to_have_text("65 %")
        assert "temperature_sensor" not in manager.config["rooms"][0]
        assert manager.config["rooms"][0]["humidity_sensor"] == "sensor.wet"
        assert not received
        await detail.get_by_role("button", name="Réglages").click()
        await panel.get_by_role("button", name="Mesures").click()
        drawer = panel.locator(".drawer")
        selectors = drawer.locator("ha-entities-picker")

        async def select_two(group, labels):
            pickers = group.locator("ha-entity-picker")
            for i, label in enumerate(labels):
                add = pickers.last
                if i:
                    await add.get_by_role("button", name="Ajouter une entité").click()
                    if width < 600:
                        await expect(
                            add.locator("ha-bottom-sheet dialog.open:not(.show)")
                        ).to_be_visible()
                    await (
                        add.get_by_role("option").get_by_text(label, exact=True).click()
                    )
                else:
                    await select_entity(add, label, mobile=width < 600)
                await expect(pickers).to_have_count(i + 2)
                await expect(add.get_by_role("option").first).to_be_hidden()
                await expect(add.locator("ha-bottom-sheet dialog[open]")).to_be_hidden()

        await select_two(selectors.first, ["Sonde murale", "Sonde table"])
        await drawer.get_by_role("spinbutton", name="Âge maximal").fill("90")
        await drawer.locator("ha-switch").click()
        await select_two(selectors.last, ["Vanne gauche", "Vanne droite"])
        await fits(panel)
        assert not received
        await drawer.get_by_role("button", name="Enregistrer", exact=True).click()
        await expect(drawer).to_have_count(0)
        await expect(panel.locator('ha-button[slot="fab"]')).to_be_hidden()
        await panel.locator('nav a[href="/climate-manager/overview"]').click()
        await expect(measured).to_have_text("20,5 °C")
        assert manager.config["rooms"][0]["temperature_max_age"] == 90
        assert sorted(received) == [("number.droite", 20.5), ("number.gauche", 20.5)]
        hass.states.async_set("sensor.table", "unavailable", air)
        await expect(measured).to_have_text("21,5 °C")
        hass.states.async_set("sensor.wall", "unknown", air)
        await expect(measured).to_have_text("—")
        await expect(card.locator(".reason")).to_contain_text("Sonde indisponible")
        await open_room(panel, card)
        await expect(detail.get_by_text("Aucune température valide.")).to_be_visible()
        assert calls.empty()
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 390)])
async def test_window_countdown(climate_server, monkeypatch, engine, width, tmp_path):
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)
    rooms[2]["name"] = "Chambre principale"
    common = {
        "nom": "Congés",
        "conditions": [
            {"condition": "state", "entity_id": "input_boolean.conges", "state": "on"}
        ],
        "targets": {rooms[2]["id"]: "away"},
    }
    window = "binary_sensor.window"
    rooms[0].update(contacts=[window], rules=[])
    hass.states.async_set(window, "off")

    async def accept_stop(call):
        assert call.data["hvac_mode"] == "off"

    hass.services.async_register("climate", "set_hvac_mode", accept_stop)
    await manager.replace(0, {"common_rules": [common], "rooms": rooms})
    manager.ctrl.startup_until = time.time() + 60
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
        )
        panel = await open_panel(page, hass, url)
        banner = panel.locator("main > ha-alert.wait")
        await expect(banner).to_have_js_property("alertType", "info")
        await expect(banner).to_contain_text("Pilotage auto dans")
        countdown = banner.get_by_role("timer")
        await expect(countdown).to_be_visible()
        await expect(countdown).not_to_have_text(await countdown.inner_text())
        await fits(panel, editing=False)
        manager.ctrl.startup_until = None
        manager.notify()
        await expect(banner).to_have_count(0)
        if width < 600:
            # Reproduce the Companion app's status bar and home indicator.
            await page.add_style_tag(
                content=""":root {
                    --app-safe-area-inset-top: 62px !important;
                    --app-safe-area-inset-bottom: 34px !important;
                }"""
            )
            shell = panel.locator("hass-tabs-subpage")
            toolbar = await shell.locator(".toolbar-content").bounding_box()
            assert toolbar["y"] == 62
            tabs = shell.locator("nav.bottom-bar a")
            await expect(tabs).to_have_count(4)
            for tab in await tabs.all():
                await expect(tab).to_be_in_viewport(ratio=1)
                bounds = await tab.bounding_box()
                assert (
                    bounds["y"] + bounds["height"] <= page.viewport_size["height"] - 34
                )
        card = panel.locator("ha-card.compact").first
        timer = card.get_by_role("timer")
        await expect(card.locator(".setpoint strong")).to_have_text("18 °C")
        await expect(panel.get_by_text("Chauffage par pièce")).to_have_count(0)
        await expect(card.locator(".mode")).to_be_checked()
        detail = await open_room(panel, card)
        await expect(detail.locator(".timeline")).to_have_count(0)
        await expect(detail.get_by_text("Aujourd’hui", exact=True)).to_have_count(0)
        await expect(detail.locator(".source")).to_contain_text(
            "Aucun changement prévu"
        )
        await page.keyboard.press("Escape")
        mark = card.locator(".room-symbol")
        await expect(mark).to_have_accessible_name("État de chauffe inconnu")
        # HA can replace a tile between locating it and reading its style.
        color = """async panel => {
            const icon = () => panel.shadowRoot.querySelector("ha-card.compact .room-symbol");
            await Promise.allSettled(icon().getAnimations().map(a => a.finished));
            return getComputedStyle(icon()).backgroundColor;
        }"""
        neutral = await panel.evaluate(color)
        thermostat = rooms[0]["climate"]
        attrs = hass.states.get(thermostat).attributes
        # A change in hvac_action alone must update the icon without a reload.
        hass.states.async_set(thermostat, "heat", dict(attrs, hvac_action="idle"))
        await expect(mark).to_have_accessible_name("Au repos")
        await expect(card.locator(".temperature-wave.heating")).to_be_hidden()
        idle = await panel.evaluate(color)
        hass.states.async_set(thermostat, "heat", dict(attrs, hvac_action="heating"))
        await expect(mark).to_have_accessible_name("En chauffe")
        await expect(card.locator(".temperature-wave.heating")).to_be_visible()
        heating = await panel.evaluate(color)
        assert neutral and idle and heating
        assert len({neutral, idle, heating}) == 3

        # The wave reflects the valve action, independently of confirmation.
        second = panel.locator("ha-card.compact").nth(1)
        other = rooms[1]["climate"]
        reported = dict(hass.states.get(other).attributes, hvac_action="preheating")
        hass.states.async_set(other, "heat", reported)
        await expect(second.locator(".temperature-wave.heating")).to_be_visible()
        await expect(
            second.locator(".temperature-wave.heating i").first
        ).to_be_visible()
        await expect(second.locator(".reason")).to_have_text("Écart de consigne")
        await open_room(panel, second)
        await expect(detail.locator(".valve")).to_have_text("Vanne à 18 °C")
        hass.states.async_set(other, "heat", dict(reported, temperature=19))
        await expect(detail.locator(".valve")).to_be_hidden()
        await page.keyboard.press("Escape")
        await expect(second.locator(".temperature-wave.heating")).to_be_visible()
        await expect(second.locator(".reason")).to_have_text("Séchage")
        colors = """panel => {
            const style = getComputedStyle(panel.shadowRoot.querySelector("ha-card.compact"));
            return [style.backgroundColor, style.borderColor, style.boxShadow];
        }"""
        auto_colors = await panel.evaluate(colors)
        assert all(auto_colors)
        if width >= 1200:
            positions = await panel.locator("ha-card.compact").evaluate_all(
                """cards => cards.slice(0, 3).map(c =>
                    ['.measurements', '.setpoint', '.reason'].map(selector =>
                        c.querySelector(selector).getBoundingClientRect().top))"""
            )
            assert positions[0] == positions[1] == positions[2]
        await expect(timer).to_have_count(0)
        pill = card.locator(".reason .window-pill")
        contact = {"friendly_name": "Fenêtre du bureau"}
        hass.states.async_set(window, "on", contact)
        await expect(timer).to_be_visible()
        await expect(pill).to_have_accessible_name("Ouverture · Fenêtre du bureau")
        await expect(pill).to_contain_text("Ouverte")
        await expect(pill.get_by_role("timer")).to_have_text(
            re.compile(r"^\d:[0-5]\d$")
        )
        await expect(card.locator(".temperature-wave.heating")).to_be_visible()
        await expect(card.locator(".setpoint strong")).to_have_text("18 °C")
        await open_room(panel, card)
        await expect(detail.locator(".source")).to_contain_text("Éco")
        await expect(detail.locator(".valve")).to_be_hidden()
        await page.keyboard.press("Escape")
        await expect(timer).not_to_have_text(await timer.inner_text())
        await expect(card.locator("ha-alert")).to_have_count(0)
        await fits(panel, editing=False)
        hass.states.async_set(window, "off")
        await expect(timer).to_have_count(0)
        await expect(pill).to_have_count(0)
        await expect(card.locator(".temperature-wave.heating")).to_be_visible()
        await expect(card.locator(".setpoint strong")).to_have_text("18 °C")

        # A confirmed opening replaces the timer, even before the valve echoes.
        hass.states.async_set(window, "on", contact, timestamp=time.time() - 130)
        await expect(pill).to_have_text("Fenêtre ouverte")
        await expect(timer).to_have_count(0)
        await expect(card.locator(".setpoint strong")).to_have_text("Arrêt")
        await open_room(panel, card)
        openings = detail.locator(".openings")
        await expect(openings).to_have_text("1 ouvert")
        await openings.click()
        await expect(detail.locator(".contact-list")).to_contain_text(
            "Fenêtre du bureau"
        )
        await expect(detail.locator(".mini-info > .next").first).to_contain_text(
            "Fenêtre du bureau"
        )
        await expect(detail.locator(".contact-list small")).to_contain_text("Depuis")
        await expect(detail.locator(".valve")).to_have_text("Vanne à 18 °C")
        await expect(card.locator(".temperature-wave.heating")).to_be_visible()
        await fits(panel, editing=False)
        hass.states.async_set(thermostat, "off", dict(attrs, hvac_action="off"))
        await expect(detail.locator(".valve")).to_be_hidden()
        await expect(detail.locator(".contact-list")).to_be_visible()
        await expect(detail.locator(".activity")).to_have_text("Chauffage suspendu")
        await page.screenshot(path=tmp_path / "opened.png")
        await page.keyboard.press("Escape")
        await expect(card.locator(".temperature-wave.heating")).to_be_hidden()

        # The valve's own recovery must not count down as a window transition.
        hass.states.async_set(thermostat, "unavailable")
        await expect(card.locator(".reason")).to_have_text("Vanne hors ligne")
        hass.states.async_set(thermostat, "off", dict(attrs, hvac_action="off"))
        await expect(pill).to_have_text("Fenêtre ouverte")
        await open_room(panel, card)
        await expect(detail.locator(".next.wait")).to_contain_text(
            "En attente de stabilisation"
        )
        await page.keyboard.press("Escape")
        await expect(pill.get_by_role("timer")).to_have_count(0)
        hass.states.async_set(window, "off", contact, timestamp=time.time() - 70)
        await expect(pill).to_have_accessible_name("Fermeture · Fenêtre du bureau")
        await expect(pill).to_contain_text("Fermée")
        await expect(pill.get_by_role("timer")).to_have_text(re.compile(r"^0:[0-5]\d$"))
        await expect(card.locator(".setpoint strong")).to_have_text("Arrêt")
        await fits(panel, editing=False)
        await manager.ctrl.async_mode(rooms[0]["id"], True)
        await expect(card.locator(".mode")).not_to_be_checked()
        await expect(pill).to_have_count(0)
        assert await panel.evaluate(colors) == auto_colors
        await expect(card.locator(".temperature-wave.heating")).to_be_hidden()
        assert await panel.evaluate(color) == idle
        await expect(card.locator(".reason")).to_have_text("Manuel")
        await open_room(panel, card)
        await expect(detail.locator(".source")).to_contain_text("Planning en pause")
        await expect(detail.locator(".timeline")).to_have_count(0)
        await expect(detail.locator(".source .profile-label")).to_have_text("Manuel")
        await expect(detail.locator("ha-alert")).to_have_count(0)
        await expect(openings).to_have_text("1 fermé")
        await openings.click()
        hass.states.async_set(window, "unavailable")
        await expect(detail.locator("ha-alert")).to_contain_text("Contact indisponible")
        await expect(openings).to_have_text("1 indisponible")
        await expect(detail.locator(".contact-list strong")).to_have_text(
            "Indisponible"
        )
        await manager.ctrl.async_enable(False)
        await expect(detail.locator(".source")).to_contain_text(
            "Pilotage global arrêté"
        )
        await page.keyboard.press("Escape")
        await expect(card.locator(".reason")).to_have_text("Défaut de pilotage")
        hass.states.async_set(window, "off")
        await expect(card.locator(".reason")).to_have_text("Pilotage global arrêté")
        await manager.ctrl.async_enable(True)
        await expect(card.locator(".reason")).to_have_text("Manuel")
        await panel.locator('nav a[href="/climate-manager/rooms"]').click()
        await expect(panel.locator(".schedules-view")).to_be_visible()
        await panel.locator(".modes").get_by_role("button", name="Profils").click()
        profiles = panel.locator(".profiles-view")
        await expect(profiles.locator(".advance")).to_have_count(0)
        await expect(profiles.locator(".profile-room").nth(2)).to_contain_text("16°")
        await expect(profiles.get_by_text("Avance", exact=True)).to_have_count(0)
        await expect(panel.get_by_text("Profils par pièce")).to_have_count(0)
        await fits(panel, editing=False)
        # A save in another session can reorder or remove the selected room.
        await profiles.locator(".profile-room .room-name").first.click()
        await expect(page).to_have_url(url + "/climate-manager/rooms/room_0")
        await manager.replace(
            manager.revision, {**manager.config, "rooms": rooms[::-1]}
        )
        await expect(panel).to_have_js_property("revision", manager.revision)
        await expect(page).to_have_url(url + "/climate-manager/rooms/room_0")
        await expect(panel.locator(".sheet-picker ha-button").first).to_have_text(
            "Bureau 0"
        )
        await manager.replace(manager.revision, {**manager.config, "rooms": rooms[1:]})
        await expect(profiles).to_be_visible()
        await expect(page).to_have_url(url + "/climate-manager/rooms")
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("webkit", 402), ("chromium", 1280)])
async def test_panel_scroll(climate_server, monkeypatch, engine, width):
    """Keep independent positions through redraws, edits and list → room → list."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    rooms = setup_rooms(hass) + [make_room(i) for i in range(7, 16)]
    common = [
        {
            "nom": f"Règle {i}",
            "conditions": rooms[0]["rules"][0]["conditions"],
            "targets": {"room_0": "home"},
        }
        for i in range(10)
    ]
    await entry.runtime_data.replace(0, {"rooms": rooms, "common_rules": common})
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 610},
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
        )
        page.set_default_timeout(10000)
        panel = await open_panel(page, hass, url, path="/config")
        scroll = panel.locator(".page")
        drawer = panel.locator(".drawer")
        save = panel.locator('ha-button[slot="fab"]')

        async def position(element=scroll):
            # Check after layout, not while the previous controls are still present.
            return await element.evaluate("""async n => {
                await new Promise(requestAnimationFrame);
                await new Promise(requestAnimationFrame);
                return n.scrollTop;
            }""")

        await panel.locator(".rule-switch").last.click()
        await expect(save).to_be_visible()
        await scroll.evaluate("n => n.scrollTop = 320")
        # A second refresh can arrive before the first one has painted.
        await panel.evaluate("p => {p.render(); p.render()}")
        assert await position() == 320
        await panel.locator(".vacation ha-list-item-button").click()
        await expect(drawer.locator("ha-entity-picker")).to_be_visible()
        before = await position()
        assert before > 0
        await drawer.get_by_role("button", name="Fermer", exact=True).click()
        await expect(drawer).to_have_count(0)
        assert await position() == before
        await save.click()
        await expect(save).to_be_hidden()
        await expect(page).to_have_url(url + "/climate-manager/config")
        assert await position() == before

        await panel.locator('nav a[href="/climate-manager/overview"]').click()
        await expect(panel.locator(".room-grid")).to_be_visible()
        await scroll.evaluate("n => n.scrollTop = 90")
        await panel.evaluate("""p => {
            const update = {revision: p.revision, status: p.status};
            p.receive(p.session, update);
            p.receive(p.session, update);
        }""")
        assert await position() == 90
        # HA sometimes keeps an inactive panel mounted but hidden. WebKit
        # reports scrollTop = 0 if a redraw happens in that state.
        await panel.evaluate("p => { p.style.display = 'none'; p.render(); }")
        await expect(panel).to_be_hidden()
        await position()
        await panel.evaluate("p => p.style.display = ''")
        assert await position() == 90

        await panel.locator('nav a[href="/climate-manager/rooms"]').click()
        await expect(panel.locator(".schedules-view")).to_be_visible()
        assert await position() == 0
        await scroll.evaluate("n => n.scrollTop = 48")
        await panel.locator(".weekdays ha-button:not(.selected)").first.click()
        assert await position() == 48
        await panel.locator(".schedules-view .comparison-row").first.click()
        await expect(panel.locator(".room-settings")).to_be_visible()
        assert await position() == 0
        await panel.get_by_role("button", name="Pilotage").click()
        await expect(drawer.locator("ha-switch").last).to_be_visible()
        if width < 600:
            await wait_for_sheet(panel)
        body = drawer.locator(".detail")
        await body.evaluate("n => n.scrollTop = n.scrollHeight")
        before = await position(body)
        assert before > 0
        await drawer.locator("ha-switch").last.click()
        await expect(drawer).to_contain_text("30 min au maximum")
        assert await position(body) == before
        await drawer.get_by_role("button", name="Fermer", exact=True).click()
        await panel.get_by_role("button", name="Toutes les pièces", exact=True).click()
        await expect(panel.locator(".schedules-view")).to_be_visible()
        assert await position() == 48
        # Closing Pilotage now stages the change. Save it before leaving HA's
        # panel so the analysis page has the same content on both visits.
        await expect(save).to_be_visible()
        await save.click()
        await expect(save).to_be_hidden()
        assert await position() == 48

        await panel.locator('nav a[href="/climate-manager/analysis"]').click()
        await expect(panel.locator(".heat-summary")).to_be_visible()
        bottom = await scroll.evaluate(
            "n => n.scrollTop = n.scrollHeight - n.clientHeight"
        )
        assert bottom > 0
        await panel.locator(".heat-row .room-name").last.click()
        await expect(panel.locator(".room-analysis")).to_be_visible()
        await page.go_back()
        await expect(panel.locator(".heat-summary")).to_be_visible()
        assert await position() == bottom

        await panel.locator(".heat-row .room-name").first.click()
        heating = panel.locator("button.thermal-heating")
        await panel.locator(".forecast-toggle").click()
        interval = panel.locator(".forecast-options button").last
        await interval.click()
        await heating.click()
        await scroll.evaluate("n => n.scrollTop = n.scrollHeight")
        before = await position()
        assert before > 0
        # HA may reuse the panel or create a new element after a route change.
        for event in ("learning", "remount", "back"):
            previous = await heating.evaluate_handle("n => n")
            if event == "learning":
                entry.runtime_data.learning.changed()
            elif event == "remount":
                await panel.evaluate("""p => {
                    const parent = p.parentNode;
                    p.remove();
                    parent.append(p);
                }""")
            else:
                await page.evaluate("""() => {
                    history.pushState(null, "", "/profile/general");
                    window.dispatchEvent(new CustomEvent("location-changed"));
                }""")
                await expect(panel).to_be_hidden()
                await page.go_back()
            await page.wait_for_function("n => !n.isConnected", arg=previous)
            await expect(heating).to_have_attribute("aria-expanded", "true")
            await expect(interval).to_have_attribute("aria-pressed", "true")
            await expect(panel.locator(".page.keep-scroll")).to_have_count(0)
            assert await position() == before, event
        # Repeated calculations in the drawer leave the page in place.
        await panel.locator(".thermal").get_by_role("button", name="Détails").click()
        actions = panel.locator(".drawer-actions")
        for _ in range(2):
            await actions.get_by_role("button", name="Recalculer").click()
            await expect(actions.get_by_role("status")).to_contain_text(
                "Recalcul terminé"
            )
            await expect(panel.locator(".page.keep-scroll")).to_have_count(0)
            assert await position() == before
        await panel.locator(".drawer").get_by_role("button", name="Fermer").click()
        assert await position() == before
        await panel.get_by_role("button", name="Toutes les pièces", exact=True).click()
        await panel.locator(".heat-row .room-name").first.click()
        await expect(heating).to_have_attribute("aria-expanded", "false")
        assert await position() == 0
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1440), ("webkit", 390)])
async def test_drawer_navigation(climate_server, monkeypatch, engine, width):
    """The visible part of the room stays usable without applying the open form."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)
    await manager.replace(0, {**manager.config, "rooms": rooms})
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 850},
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
        )
        page.set_default_timeout(10000)
        panel = await open_panel(page, hass, url)
        await expect(panel.locator('[slot="toolbar-icon"]')).to_have_count(0)
        await open_settings(panel)

        def button(name):
            return panel.get_by_role("button", name=name, exact=True)

        drawer = panel.locator(".drawer")
        dialog = panel.locator("ha-dialog")
        save = panel.locator('ha-button[slot="fab"]')

        async def open_profile(label):
            if width < 600 and await drawer.count():
                # Collapse the expanded sheet to switch profiles behind it.
                await panel.locator("ha-snap-bottom-sheet").evaluate(
                    "el => el.snapTo('half')"
                )
                await wait_for_sheet(panel)
            await panel.locator(".profile").get_by_role("button", name=label).click()

        await expect(save).to_be_hidden()
        name = drawer.get_by_role("textbox", name="Nom du profil")
        await button("Options de la pièce").click()
        remove = panel.locator("ha-dropdown-item").filter(has_text="Supprimer la pièce")
        await expect(remove).to_have_attribute("variant", "danger")
        await remove.click()
        await expect(dialog.locator('ha-button[variant="danger"]')).to_have_attribute(
            "appearance", "accent"
        )
        await dialog.get_by_role("button", name="Annuler").click()
        await dialog.wait_for(state="detached")
        await open_profile("Confort")
        await expect(drawer).to_have_attribute("aria-modal", "false")
        await expect(name).to_have_value("Confort")
        await expect(drawer.get_by_role("button", name="Fermer")).to_be_focused()
        await expect(
            drawer.get_by_role("button", name="Options du profil")
        ).to_be_visible()
        await expect(drawer.locator(".drawer-actions ha-button")).to_have_text(
            "Enregistrer"
        )
        # Select the field in the same frame, just before the drawer's initial focus.
        await panel.evaluate("""panel => {
            const root = panel.shadowRoot;
            root.addEventListener("click", () => requestAnimationFrame(() => {
                root.querySelector(".drawer ha-input").focus();
            }), {capture: true, once: true});
        }""")
        await open_profile("Éco")
        await expect(name).to_have_value("Éco")
        await expect(name).to_be_focused()
        await page.keyboard.press("ControlOrMeta+a")
        await page.keyboard.insert_text("Économie")
        await expect(name).to_have_value("Économie")
        await button("Fermer").click()
        await expect(panel.get_by_role("button", name="Économie")).to_be_visible()
        await expect(save).to_have_text("Enregistrer")
        await expect(save).to_be_in_viewport(ratio=1)
        await expect(button("Annuler")).to_have_count(0)
        await expect(panel.locator("footer")).to_have_count(0)
        if width < 600:
            await page.add_style_tag(
                content=":root {--app-safe-area-inset-bottom:34px!important}"
            )
        pos = await save.bounding_box()
        assert 12 <= width - pos["x"] - pos["width"] <= 24
        bottom = pos["y"] + pos["height"]
        if width < 600:
            tabs = await panel.locator("nav.bottom-bar").bounding_box()
            assert 8 <= tabs["y"] - bottom <= 36
            # Only the button floats. The scroller reaches the tab bar,
            # including on devices with a bottom safe area.
            area = await panel.locator(".page").bounding_box()
            assert area["y"] + area["height"] == pytest.approx(tabs["y"], abs=1)
        else:
            assert 12 <= page.viewport_size["height"] - bottom <= 24
        await panel.locator(".page").evaluate("el => el.scrollTop = el.scrollHeight")
        assert await save.bounding_box() == pos
        await open_profile("Confort")
        await expect(save).to_have_count(0)
        await name.fill("Saisie en cours")
        await open_profile("Économie")
        await expect(dialog).to_have_count(0)
        await expect(name).to_have_value("Économie")
        assert (
            await panel.evaluate("p=>p.config.rooms[0].profiles.home.name")
            == "Saisie en cours"
        )
        assert manager.config["rooms"][0]["profiles"]["idle"]["name"] == "Éco"

        if width >= 600:
            tab = panel.locator('nav a[href="/climate-manager/config"]')
            await name.fill("Autre saisie")
            await tab.click()
            await expect(dialog).to_have_count(0)
            assert (
                await panel.evaluate("p=>p.config.rooms[0].profiles.idle.name")
                == "Autre saisie"
            )
            await expect(panel.locator(".common-rules")).to_be_visible()
            await expect(drawer).to_have_count(0)
            await expect(save).to_be_hidden()
            await panel.locator('nav a[href="/climate-manager/rooms"]').click()
            await expect(save).to_be_visible()
            await panel.locator(".schedules-view .comparison-row").first.click()
            await expect(
                panel.get_by_role("button", name="Autre saisie")
            ).to_be_visible()
            await page.goto(url + "/config/integrations", wait_until="domcontentloaded")
            await expect(
                page.locator('ha-integration-card a[href$="/climate_manager"]')
            ).to_be_visible()
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 402)])
async def test_drawer_save(climate_server, monkeypatch, tmp_path, engine, width):
    """Save once from the drawer. Validation and failed writes retain the form."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)
    room = rooms[0]
    room["profiles"]["home"].update(temperature=21, tolerance=0.5)
    room["profiles"]["night"].update(temperature=18.5, tolerance=0.5)
    room["profiles"]["vacation"] = {
        "name": "Vacances",
        "temperature": 17,
        "tolerance": 0,
    }
    await manager.replace(0, {"rooms": rooms, "common_rules": []})
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 874},
            is_mobile=width < 600,
            has_touch=width < 600,
            color_scheme="dark" if width < 600 else "light",
            service_workers="block",
        )
        page.set_default_timeout(9000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        panel = await open_panel(page, hass, url, path="/rooms/room_0")
        drawer = panel.locator(".drawer")
        save = drawer.get_by_role("button", name="Enregistrer", exact=True)
        profiles = panel.locator(".profile-tiles")
        await expect(profiles.locator(".profile-margin")).to_have_text(["± 0,5 °C"] * 2)
        assert await profiles.evaluate("""grid => {
            const boxes = [...grid.querySelectorAll('.setpoint-value')].map(v => v.getBoundingClientRect());
            return boxes.length === 5 && boxes.every(b => Math.abs(b.top - boxes[0].top) < 1)
                && [...grid.querySelectorAll('.profile-margin')].every(m =>
                    m.getBoundingClientRect().top > boxes[0].top + 10);
        }""")
        await page.screenshot(path=tmp_path / "aligned.png", animations="disabled")
        await profiles.get_by_role("button", name=re.compile("^Confort")).click()
        if width < 600:
            await wait_for_sheet(panel)
        await expect(save).to_be_in_viewport(ratio=1)
        footer = await drawer.locator(".drawer-actions").bounding_box()
        button = await save.bounding_box()
        assert button["x"] + button["width"] == pytest.approx(
            footer["x"] + footer["width"], abs=1
        )
        await expect(drawer.locator(".pending-edits")).to_be_hidden()
        await expect(panel.locator('ha-button[slot="fab"]')).to_have_count(0)
        await fits(panel)
        await page.screenshot(path=tmp_path / "profile-save.png", animations="disabled")
        await drawer.get_by_role("button", name="Options du profil").click()
        await expect(drawer.locator("ha-dropdown-item")).to_be_visible()
        await page.screenshot(path=tmp_path / "profile-menu.png", animations="disabled")
        await page.keyboard.press("Escape")
        await expect(drawer.locator("ha-dropdown-item")).to_be_hidden()
        await increase_setpoint(drawer).click()
        await save.click()
        await expect(drawer).to_have_count(0)
        await expect(
            panel.get_by_role("button", name="Enregistrer", exact=True)
        ).to_be_hidden()
        assert manager.revision == 2
        assert manager.config["rooms"][0]["profiles"]["home"]["temperature"] == 21.5
        await panel.get_by_role("button", name="Créer un profil").click()
        name = drawer.get_by_role("textbox", name="Nom du profil")
        await name.fill("Confort")
        await save.click()
        await expect(drawer.locator("ha-alert")).to_contain_text("déjà utilisé")
        await name.fill("Lecture")
        await panel.evaluate("""p => {
            const call = p.call.bind(p);
            p.call = (command,args) => {
                if (command !== "save") return call(command,args);
                p.call = call;
                return Promise.reject(new Error("Échec temporaire"));
            };
        }""")
        await save.click()
        await expect(drawer.locator("ha-alert")).to_contain_text("Échec temporaire")
        await expect(name).to_have_value("Lecture")
        assert await panel.evaluate(
            "p => !p.dirty && !p.config.rooms[0].profiles.lecture"
        )
        assert manager.revision == 2
        await save.click()
        await expect(drawer).to_have_count(0)
        assert manager.revision == 3
        assert manager.config["rooms"][0]["profiles"]["lecture"]["name"] == "Lecture"
        # A previous draft is flagged in the footer and saved in the same revision.
        await profiles.get_by_role("button", name=re.compile("^Éco")).click()
        await increase_setpoint(drawer).click()
        await drawer.get_by_role("button", name="Fermer", exact=True).click()
        assert manager.revision == 3
        await panel.get_by_role("button", name="Pilotage").click()
        await expect(drawer.locator(".pending-edits")).to_be_visible()
        await drawer.get_by_role("textbox", name="Nom de la pièce").fill("Séjour")
        await save.click()
        await expect(drawer).to_have_count(0)
        assert manager.revision == 4
        assert manager.config["rooms"][0]["name"] == "Séjour"
        assert manager.config["rooms"][0]["profiles"]["idle"]["temperature"] == 18.5
        assert not await panel.evaluate("p => p.dirty")
        assert not errors
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 390), ("webkit", 1280)])
async def test_profile_draft_and_save(climate_server, monkeypatch, engine, width):
    """Closing stages an edit. Only saving persists it, exactly once."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:2]
    room = rooms[1]
    common = {
        "nom": "Long séjour",
        "conditions": [
            {"condition": "state", "entity_id": "input_boolean.conges", "state": "on"}
        ],
        "targets": {room["id"]: "away"},
    }
    await manager.replace(0, {"rooms": rooms, "common_rules": [common]})
    revision = manager.revision
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 720},
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
        )
        page.set_default_timeout(8000)
        path = "/rooms/" + room["id"]
        panel = await open_panel(page, hass, url, path=path)
        drawer = panel.locator(".drawer")
        save = panel.get_by_role("button", name="Enregistrer", exact=True)
        close = drawer.get_by_role("button", name="Fermer", exact=True)
        night = panel.locator(".profile").get_by_role(
            "button", name=re.compile("^Nuit")
        )
        checkbox = drawer.get_by_role("checkbox", name="Hors créneau")
        delete = drawer.get_by_role("button", name="Options du profil")

        await night.click()
        actions = drawer.locator(".drawer-actions > ha-button")
        await expect(actions).to_have_text(["Enregistrer"])
        await expect(delete).to_be_in_viewport(ratio=1)
        await expect(drawer.get_by_text("Valider", exact=True)).to_have_count(0)
        await expect(checkbox).to_have_count(0)
        await drawer.get_by_role("button", name="Fermer", exact=True).click()
        await expect(save).to_be_hidden()
        await expect(panel.locator(".profile .setpoint-value").nth(2)).to_have_text(
            "17 °C"
        )
        await night.click()
        if width < 600:
            await wait_for_sheet(panel)
            sheet = panel.locator("ha-snap-bottom-sheet.mobile-sheet")
            name = drawer.get_by_role("textbox", name="Nom du profil")
            await name.fill("")
            await sheet.evaluate("s => s.closeSheet()")
            await expect(drawer.get_by_text("Abandonner la saisie")).to_be_visible()
            await wait_for_sheet(panel)
            await expect(name).to_have_value("")
            assert not await panel.evaluate("p => p.dirty")
            await name.fill("Nuit")
        await increase_setpoint(drawer).click()
        if width < 600:
            await sheet.evaluate("s => s.closeSheet()")
        else:
            await close.press("Escape")
        await expect(panel.locator(".profile .setpoint-value").nth(2)).to_have_text(
            "17,5 °C"
        )
        await expect(save).to_be_visible()
        await expect(
            panel.get_by_role("button", name=re.compile("^Informations"))
        ).to_have_count(0)
        assert manager.revision == revision

        if width < 600:
            add = panel.get_by_role("button", name="Ajouter une règle", exact=True)
            await add.scroll_into_view_if_needed()
            assert await panel.evaluate("""p => {
                const root = p.shadowRoot;
                const add = root.querySelector(".room-rules .sheet-title ha-icon-button");
                const r = add.getBoundingClientRect();
                const hit = root.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
                return add === hit || add.contains(hit);
            }""")
            await panel.locator(".page").evaluate("n => n.scrollTop = n.scrollHeight")
            last = panel.get_by_role("button", name=re.compile("^Règles communes")).last
            await last.focus()
            await expect(last).to_be_in_viewport(ratio=1)
            assert (await last.bounding_box())["y"] + (await last.bounding_box())[
                "height"
            ] <= (await save.bounding_box())["y"]
        # Nuit is now unused. Removing it only changes the draft.
        await night.click()
        await delete_from_drawer(drawer)
        await expect(night).to_have_count(0)
        assert "night" in manager.config["rooms"][1]["profiles"]
        assert manager.revision == revision

        # A second drawer must not save the preceding changes, even on mobile.
        await (
            panel.locator(".profile")
            .get_by_role("button", name=re.compile("^Absent"))
            .click()
        )
        await delete_from_drawer(drawer)
        await expect(
            drawer.get_by_text("Remplacez d’abord", exact=False)
        ).to_be_visible()
        await increase_setpoint(drawer).click()
        await close.click()
        await expect(
            panel.get_by_text("Modifications non enregistrées")
        ).to_be_visible()
        assert manager.revision == revision
        assert manager.config["rooms"][1]["profiles"]["away"]["temperature"] == 16

        scroll = panel.locator(".page")
        await scroll.evaluate("el => el.scrollTop = 60")
        await save.click()
        await expect(save).to_be_hidden()
        await expect(page).to_have_url(url + "/climate-manager" + path)
        await expect(panel.locator(".room-settings")).to_be_visible()
        if width < 600:
            await expect(scroll).to_have_js_property("scrollTop", 60)
        assert manager.revision == revision + 1
        saved = manager.config["rooms"][1]
        assert "assignments" not in saved
        assert "advance" not in saved
        assert manager.config["common_rules"] == [common]
        assert "night" not in saved["profiles"]
        assert saved["profiles"]["away"]["temperature"] == 16.5
        assert saved["plans"] == room["plans"]

        # A new profile starts unused and can be discarded with the draft.
        await panel.get_by_role("button", name="Créer un profil").click()
        await expect(close).to_be_visible()
        await expect(delete).to_have_count(0)
        await drawer.get_by_role("textbox", name="Nom du profil").fill("Voyage")
        await close.click()
        voyage = panel.get_by_role("button", name=re.compile("^Voyage .*Non utilisé"))
        await expect(voyage).to_be_visible()
        await panel.get_by_role("button", name="Options de la pièce").click()
        await (
            panel.locator("ha-dropdown-item")
            .filter(has_text="Annuler les modifications")
            .click()
        )
        await panel.get_by_role("button", name="Abandonner").click()
        await expect(voyage).to_have_count(0)
        await expect(save).to_be_hidden()
        assert manager.revision == revision + 1
        await browser.close()


@pytest.mark.asyncio
async def test_mobile_room_headings(climate_server, monkeypatch):
    """Keep the words in room, plan and profile names intact on narrow screens."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)
    rooms[2]["name"] = "Chambre principale"
    rooms[3]["name"] = "Chambre supplémentaire"
    # Sharing Éco's icon also displays the names in the profile overview.
    rooms[3]["profiles"]["home"].update(name="Confort exceptionnel", icon="mdi:leaf")
    rooms[3]["rules"] = []
    for room in rooms[2:4]:
        room["plans"][0]["week"] = [
            [
                {"start": 0, "end": 540, "target": "home"},
                {"start": 540, "end": 570, "target": "night"},
            ]
            for _ in range(7)
        ]
    await manager.replace(0, {**manager.config, "rooms": rooms})
    async with async_playwright() as pw:
        browser = await pw.webkit.launch(executable_path=os.getenv("WEBKIT_PATH"))
        page = await browser.new_page(
            viewport={"width": 402, "height": 874},
            is_mobile=True,
            has_touch=True,
            service_workers="block",
        )
        panel = await open_panel(page, hass, url)
        # 09:00 in HA. The clock would partly cover the noon label at 320 px.
        await page.clock.set_fixed_time("2026-12-20T08:00:00Z")
        # A label can fit the card yet split a word across several lines.
        intact = r"""el => {
            const text = [...el.childNodes].find(n => n.nodeType === Node.TEXT_NODE);
            const range = document.createRange();
            return [...text.data.matchAll(/\S+/g)].every(word => {
                range.setStart(text, word.index);
                range.setEnd(text, word.index + word[0].length);
                return range.getClientRects().length === 1;
            });
        }"""
        aligned = """([a, b]) =>
            Math.abs(a.getBoundingClientRect().top - b.getBoundingClientRect().top) < 1"""
        for tab in ("schedules", "rooms", "analysis"):
            section = "analysis" if tab == "analysis" else "rooms"
            await panel.locator(f'nav a[href="/climate-manager/{section}"]').click()
            if tab != "analysis":
                await (
                    panel.locator(".modes")
                    .get_by_role(
                        "button", name="Plannings" if tab == "schedules" else "Profils"
                    )
                    .click()
                )
            if tab == "schedules":
                view = panel.locator(".schedules-view")
                await expect(view.locator(".legend")).to_have_count(0)
                # Identical slot widths, different profile names. Keep the
                # temperature alone when the full name would be clipped.
                short = view.locator(".track").nth(2).locator("b")
                long = view.locator(".track").nth(3).locator("b").first
                await expect(short.first).to_have_text("Confort · 21°")
                await expect(short.first.locator("span")).to_be_in_viewport(ratio=0.95)
                await expect(long).to_be_in_viewport(ratio=0.95)
                await expect(long.locator("span")).not_to_be_in_viewport(ratio=0.1)
                await expect(short.nth(1)).to_be_hidden()
                tick = panel.locator(".live .scale span").last
                midday = view.locator(".scale span").nth(2)
                await expect(view.locator(".scale time")).to_have_text("09:00")
                await expect(midday).to_have_css("visibility", "visible")
                await page.set_viewport_size({"width": 320, "height": 874})
                await expect(midday).to_have_css("visibility", "hidden")
                await page.set_viewport_size({"width": 402, "height": 874})
                await expect(midday).to_have_css("visibility", "visible")
                assert await tick.evaluate("""el => {
                    const range = document.createRange();
                    range.selectNodeContents(el);
                    return range.getBoundingClientRect().right <=
                        el.parentElement.getBoundingClientRect().right + 1;
                }""")
            index = 3 if tab == "rooms" else 2
            if tab == "rooms":
                values = (
                    panel.locator(".profile-room")
                    .nth(index)
                    .locator(".profile-values.named strong")
                )
                await expect(values).to_have_count(4)
                assert await values.evaluate_all(aligned)
            await (
                panel.locator(".comparison-row .room-name, .profile-room .room-name")
                .nth(index)
                .click()
            )
            picker = panel.locator(".sheet-picker ha-button")
            await expect(picker).to_have_text(rooms[index]["name"])
            for width in (402, 390, 320):
                await page.set_viewport_size({"width": width, "height": 874})
                await expect(picker).to_be_in_viewport(ratio=1)
                assert await panel.locator(".sheet-top").evaluate(
                    "el => el.scrollWidth <= el.clientWidth + 1"
                )
                assert await picker.evaluate(intact)
                if tab == "schedules":
                    assert await panel.locator(".plan-menu ha-button").evaluate(intact)
                    await expect(panel.locator(".week .track b").first).to_have_text(
                        "Confort · 21°"
                    )
                elif tab == "rooms":
                    profile = panel.locator(".profile").first
                    for tile in (profile, panel.locator(".profile").nth(2)):
                        await expect(
                            tile.get_by_role("button")
                        ).to_have_accessible_name(re.compile("Créneaux du planning"))
                    await expect(profile.locator(".profile-title")).to_have_text(
                        "Confort exceptionnel"
                    )
                    assert await panel.locator(".profile .setpoint-value").evaluate_all(
                        aligned
                    )
                    await fits(panel, editing=False)
                    await expect(profile.locator(".setpoint-value")).to_be_in_viewport(
                        ratio=1
                    )
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("engine", "width"),
    [("chromium", 375), ("chromium", 1280), ("webkit", 390), ("webkit", 1440)],
)
async def test_create_edit_and_compare(
    climate_server, monkeypatch, tmp_path, engine, width
):
    hass, entry, url = climate_server
    # The unrelated service catalogue imports optional camera and voice libraries.
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    hass.states.async_set(
        "climate.office",
        "heat",
        {
            "friendly_name": "Bureau",
            "current_temperature": 19,
            "temperature": 18,
            "hvac_modes": ["heat", "off"],
            "min_temp": 5,
            "max_temp": 25,
            "target_temp_step": 0.5,
            "supported_features": 1,
        },
    )
    hass.states.async_set(
        "sensor.humidity",
        "50",
        {"friendly_name": "Humidité", "unit_of_measurement": "%"},
    )
    hass.states.async_set("binary_sensor.window", "off", {"friendly_name": "Fenêtre"})
    hass.states.async_set("climate.bedroom", "heat", {"friendly_name": "Chambre"})
    hass.states.async_set("input_select.mode_maison", "Présent")
    mobile = width < 600
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(f"{engine.upper()}_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            locale="fr-FR",
            timezone_id="America/Los_Angeles",
            has_touch=mobile,
            is_mobile=mobile,
            service_workers="block",
            color_scheme="dark" if mobile else "light",
        )
        errors = []
        page.on("pageerror", lambda e: errors.append(e.stack or str(e)))
        page.set_default_timeout(12000)
        panel = await open_panel(page, hass, url)

        def button(name):
            return panel.get_by_role("button", name=name, exact=True)

        async def activate(control):
            if mobile:
                await control.tap()
            else:
                await control.click()

        async def click(name):
            await activate(button(name))

        async def open_day(name):
            await click(name)
            if mobile:
                await wait_for_sheet(panel)

        async def section(name):
            await activate(panel.get_by_role("button", name=name).first)

        async def entity(section, name):
            await select_entity(
                section.locator("ha-entity-picker").first, name, mobile=mobile
            )

        async def thermostat(name, entity_id):
            form = panel.locator("ha-form").first
            await entity(form, name)
            # On mobile HA applies the selection as its picker sheet closes.
            # Wait for the new value before submitting the enclosing form.
            await expect(form.locator("ha-entity-picker")).to_have_js_property(
                "value", entity_id
            )

        async def choose(section, option):
            await section.click()
            await section.get_by_text(option, exact=True).last.click()

        await click("Ajouter une pièce")
        room_name = panel.get_by_role("textbox", name="Nom de la pièce")
        await room_name.fill("Bureau")
        await thermostat("Bureau", "climate.office")
        await click("Fermer")
        await fits(panel)
        sheet = panel.locator(".grid.sheet")
        await expect(sheet.locator(".profile")).to_have_count(2)
        for tile in await sheet.locator(".profile").all():
            await expect(tile.get_by_role("button")).to_have_accessible_name(
                re.compile("Non utilisé")
            )

        async def sheet_position():
            return await sheet.evaluate("""el => {
                const {x, width} = el.getBoundingClientRect();
                return [x, width];
            }""")

        original = await sheet_position()
        await section("Ouvertures")
        drawer = panel.locator(".drawer")
        await expect(drawer).to_be_visible()
        await expect(sheet).to_be_visible()
        assert await sheet_position() == original
        if mobile:
            await expect(panel.locator("ha-snap-bottom-sheet .drawer")).to_be_visible()
            await expect(drawer.locator(".resize")).to_be_hidden()
        else:
            handle = drawer.get_by_role("separator", name="Largeur du volet")
            before_width = (await drawer.bounding_box())["width"]
            assert before_width == 560
            await expect(drawer).to_have_css("transition-duration", "0s")
            await expect(handle).to_have_css("width", "24px")
            assert await handle.evaluate("""el => {
                const bar = getComputedStyle(el, '::after');
                return bar.opacity === '0' && bar.width === '4px'
                    && parseFloat(bar.height) === el.clientHeight;
            }""")
            box = await handle.bounding_box()
            await page.mouse.move(box["x"] + 10, box["y"] + 100)
            await page.wait_for_function(
                "el => getComputedStyle(el, '::after').opacity === '1'",
                arg=await handle.element_handle(),
            )
            await page.mouse.down()
            await page.mouse.move(box["x"] - 14, box["y"] + 100)
            assert (await drawer.bounding_box())["width"] == before_width + 24
            await page.mouse.move(width - 10, 200)
            await expect(handle).to_have_attribute("aria-valuenow", "360")
            await expect(handle).to_have_class("resize is-resizing")
            await page.mouse.up()
            await expect(handle).to_have_class("resize")
            # WebKit can keep :hover on the capture target until the next move.
            await page.mouse.move(width - 20, 200)
            await page.wait_for_function(
                "el => getComputedStyle(el, '::after').opacity === '0'",
                arg=await handle.element_handle(),
            )
            await handle.dblclick()
            assert (await drawer.bounding_box())["width"] == before_width
            await handle.press("ArrowRight")
            assert (await drawer.bounding_box())["width"] == before_width - 16
            assert await sheet_position() == original
            await handle.press("ArrowLeft")
            assert (await drawer.bounding_box())["width"] == before_width
            assert await sheet_position() == original
        contacts = drawer.locator("ha-entities-picker")
        await entity(contacts, "Fenêtre")
        # The closing HA picker can retain a hidden copy of the search option.
        await expect(drawer.locator("ha-input")).to_be_visible()
        await expect(
            contacts.get_by_text("Fenêtre", exact=True).filter(visible=True).first
        ).to_be_visible()
        await fits(panel)
        await click("Fermer")
        assert await sheet_position() == original
        await expect(sheet.locator("ha-card.room-rules")).to_be_visible()
        await expect(sheet.locator(".sheet-side [aria-expanded]")).to_have_count(0)
        await click("Ajouter une règle")
        rule = drawer.locator(".conditions")
        native = panel.locator("ha-automation-condition")
        settings = drawer.locator(".rule-settings")
        target = settings.locator("summary").filter(has_text="Consigne")
        duration = settings.get_by_role("spinbutton", name="Durée minimale")

        async def condition_option(label):
            await click("Options des conditions")
            await activate(rule.locator("ha-dropdown-item").filter(has_text=label))

        await expect(native).to_be_visible()
        await expect(drawer.get_by_role("button", name="Supprimer")).to_have_count(0)
        await expect(target).to_contain_text("Confort · 20,5 °C")
        await expect(settings.locator("summary")).to_have_count(2)
        await expect(duration).to_have_value("0")
        await duration.fill("10")
        await fits(panel)
        await drawer.screenshot(path=tmp_path / "rule-duration.png")
        missing = settings.locator("summary").filter(has_text="Donnée indisponible")
        await activate(missing)
        await expect(settings.get_by_text("Ce choix s’applique")).to_be_visible()
        await expect(settings.get_by_role("radio").first).to_be_checked()
        await activate(target)
        await expect(duration).to_have_value("10")
        await expect(native).to_be_visible()
        await activate(target)
        await fits(panel)
        await expect(button("Éditeur simple")).to_have_count(0)
        await click("Ajouter une condition")
        await select_numeric_condition(page, mobile=width < 600)
        await native.locator("ha-entity-picker").first.wait_for()
        await entity(native, "Humidité")
        await native.get_by_role(
            "button", name="Entité Humidité", exact=True
        ).wait_for()
        threshold = native.get_by_role("spinbutton", name="Au-dessus de")
        await threshold.fill("58")
        await threshold.blur()
        await expect(threshold).to_have_value("58")
        await fits(panel)
        await condition_option("Éditeur JSON")
        await expect(rule.locator(".cm-content")).to_contain_text("sensor.humidity")
        await expect(rule.locator(".cm-content")).to_contain_text("58")
        await click("Éditeur Home Assistant")
        await condition_option("Ajouter le planning de la pièce")
        dialog = panel.locator("ha-dialog")
        schedule_fields = drawer.locator(".schedule-fields")
        await expect(dialog).to_have_count(0)
        await choose(schedule_fields.locator("ha-select"), "Éco")
        await schedule_fields.get_by_role("button", name="Ajouter", exact=True).click()
        await expect(schedule_fields).to_be_hidden()
        await expect(native.get_by_role("heading")).to_have_count(2)
        await native.get_by_role("heading").last.click(position={"x": 10, "y": 8})
        await expect(
            native.get_by_role("button", name="Entité Planning de la pièce", exact=True)
        ).to_be_visible()
        assert "schedule.internal" not in hass.states.async_entity_ids()
        await fits(panel)
        await click("Fermer")
        await expect(native).to_have_count(0)
        await activate(
            panel.locator(".room-rules .rule-list ha-list-item-button").first
        )
        await expect(native.get_by_role("heading")).to_have_count(2)
        await expect(duration).to_have_value("10")
        await expect(
            drawer.locator("ha-dialog-header ha-dropdown-item").filter(
                has_text="Supprimer"
            )
        ).to_have_count(1)
        await activate(target)
        await choose(settings.locator("ha-select"), "Température fixe")
        await expect(settings.get_by_role("spinbutton", name="Fixe")).to_be_visible()
        await activate(settings.locator("ha-switch"))
        await expect(settings.get_by_text("Sans autre consigne")).to_be_visible()
        await activate(target)
        await expect(target).to_contain_text("19 °C minimum")
        await duration.fill("1441")
        await click("Fermer")
        await expect(duration).to_be_visible()
        await duration.fill("0")
        await activate(missing)
        await expect(settings.get_by_text("Ce choix s’applique")).to_be_hidden()
        await panel.get_by_role("textbox", name="Nom de la règle").fill("Ne pas garder")
        await click("Abandonner la saisie")
        # A profile keeps its visual identity when the target changes.
        markers = panel.locator(".profile .room-symbol")

        async def colors():
            return await markers.evaluate_all(
                'items => items.map(el => el.style.getPropertyValue("--room-color"))'
            )

        before = await colors()
        assert len(before) == 2 and before[1] != before[0]
        # Setpoints update the draft when the drawer closes.
        await expect(sheet.locator("ha-control-number-buttons")).to_have_count(0)
        await expect(sheet.locator('ha-icon[icon="mdi:pencil-outline"]')).to_have_count(
            0
        )
        setpoint = sheet.locator(".setpoint-value").first
        await expect(setpoint).to_have_text("20,5 °C")
        await section("Confort")
        await activate(increase_setpoint(drawer))
        await expect(
            drawer.get_by_role("spinbutton", name="Consigne")
        ).to_have_attribute("aria-valuenow", "21")
        await expect(setpoint).to_have_text("20,5 °C")
        await click("Fermer")
        await expect(setpoint).to_have_text("21 °C")
        await expect(button("Nouvelle règle Confort · 21 °C")).to_be_visible()
        assert await colors() == before
        # Move a new rule to the first position without editing the original.
        await click("Ajouter une règle")
        await panel.get_by_role("textbox", name="Nom de la règle").fill("Présence")
        await expect(drawer.get_by_text("Priorité", exact=True)).to_have_count(0)
        await condition_option("Ajouter le planning de la pièce")
        await schedule_fields.get_by_role("button", name="Ajouter", exact=True).click()
        await expect(schedule_fields).to_be_hidden()
        await click("Fermer")
        await panel.locator(".rule-list ha-list-item-button").last.press("Alt+ArrowUp")
        await expect(
            panel.locator(
                ".sheet-side .rule-list ha-list-item-button"
            ).first.get_by_role("button", name="Présence")
        ).to_be_visible()
        await expect(panel.get_by_text("Profils par situation")).to_have_count(0)
        await section("Éco")
        await fits(panel)
        await expect(drawer.get_by_role("checkbox", name="Hors créneau")).to_have_count(
            0
        )
        await click("Fermer")
        await section("Pilotage")
        await expect(
            drawer.get_by_role("spinbutton", name="Avance fixe")
        ).to_have_count(0)
        await click("Fermer")
        await click("Créer un profil")
        await drawer.get_by_role("textbox", name="Nom du profil").fill("Repos")
        await click("Fermer")
        await section("Repos")
        await delete_from_drawer(drawer)
        await expect(markers).to_have_count(2)
        await fits(panel)
        assert not entry.runtime_data.config["rooms"]
        await expect(
            panel.locator('nav a[href="/climate-manager/schedules"]')
        ).to_have_count(0)
        if mobile:
            await click("Voir les 7 jours")
        await open_day("Lundi")
        await expect(button("Enregistrer")).to_be_hidden()
        await fits(panel, editing=False)
        # Exercise both display scales on a detached calendar. No cooling command.
        assert await panel.evaluate("""el => {
            const room = el.config.rooms[0];
            const palette = (strategy) => {
                const week = Array.from({length: 7}, () => [
                    {start: 0, end: 480, target: 19},
                    {start: 480, end: 960, target: "idle"},
                    {start: 960, end: 1440, target: 24},
                ]);
                const view = el.calendar({...room, strategy}, {week});
                return [...view.querySelector(".track").children].map(s => {
                    const ctx = document.createElement("canvas").getContext("2d");
                    ctx.fillStyle = s.style.getPropertyValue("--accent");
                    ctx.fillRect(0, 0, 1, 1);
                    const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
                    return [r, g, b];
                });
            };
            const [low, eco, high] = palette("heating");
            const [cold, ecoCooling, mild] = palette("cooling");
            return eco.join() === "18,150,133" && ecoCooling.join() === eco.join() &&
                low[0] > low[2] && high[1] < low[1] &&
                cold[2] > cold[0] && cold[1] < mild[1];
        }""")
        await click("Ajouter un créneau")
        await expect(drawer).to_have_accessible_name("Ajouter un créneau")
        await expect(panel.locator(".planner")).to_be_visible()
        if mobile:
            await expect(panel.locator("ha-snap-bottom-sheet .drawer")).to_be_visible()
        start = panel.get_by_role("textbox", name="Début")
        end = panel.get_by_role("textbox", name="Fin")
        await expect(end).to_have_value("24:00")
        await start.fill("25:10")
        await click("Fermer")
        await expect(start).to_have_value("25:10")
        await start.fill("07:00")
        await end.fill("09:00")
        await click("Fermer")
        await open_day("Lundi")
        await section("07:00 – 09:00")
        await expect(drawer).to_have_accessible_name("Modifier le créneau")
        await click("Diviser")
        await expect(drawer).to_have_accessible_name("Diviser le créneau")
        await expect(
            panel.get_by_role("textbox", name="Heure de séparation")
        ).to_have_value("08:00")
        await click("Fermer")
        await open_day("Lundi")
        await section("08:00 – 09:00")
        await start.fill("07:30")
        await click("Fermer")
        await panel.get_by_text("Chevauchement", exact=False).wait_for()
        await start.fill("08:00")
        await choose(panel.locator(".detail ha-select"), "Éco · 19 °C")
        await click("Fermer")
        await open_day("Lundi")
        await expect(panel.locator(".free-slot")).to_have_count(2)
        await click("09:00 – 24:00 Plage libre")
        await expect(start).to_have_value("09:00")
        await expect(end).to_have_value("24:00")
        await click("Fermer")
        await open_day("Lundi")
        await click("Copier la journée")
        await activate(drawer.get_by_role("button", name="Mardi", exact=True))
        await click("Fermer")
        await open_day("Mardi")
        await expect(button("08:00 – 09:00 Éco")).to_be_visible()
        await fits(panel, editing=False)
        await click("Fermer")
        # Variants start with a copy and keep the native condition on the internal schedule.
        await click("Standard")
        await activate(
            panel.locator(".plan-menu ha-dropdown-item").filter(
                has_text="Ajouter une variante"
            )
        )
        await panel.get_by_role("textbox", name="Nom de la variante").fill(
            "Télétravail"
        )
        await click("Ajouter le planning de la pièce")
        await schedule_fields.get_by_role("button", name="Ajouter", exact=True).click()
        await expect(schedule_fields).to_be_hidden()
        await click("Fermer")
        await expect(native).to_have_count(0)
        await open_day("Mardi")
        await section("08:00 – 09:00")
        await delete_from_drawer(drawer)
        await expect(button("Télétravail")).to_be_visible()
        await fits(panel)
        assert not entry.runtime_data.config["rooms"]
        await click("Enregistrer")
        await expect(dialog).to_have_count(0)
        await expect(button("Enregistrer")).to_be_hidden()
        await expect(panel.locator(".room-settings")).to_be_visible()
        await panel.locator('nav a[href="/climate-manager/overview"]').click()
        card = panel.locator("ha-card.compact")
        await expect(card.locator(".mode")).to_be_checked()
        await expect(card.get_by_text("Pilotage actif", exact=True)).to_have_count(0)
        detail = await open_room(panel, card)
        await expect(detail.locator(".timeline")).to_be_visible()
        await page.keyboard.press("Escape")
        measured = card.locator(".measurements strong")
        await expect(measured).to_have_text("19 °C")
        await fits(panel, editing=False)
        # A sensor-only update must reach the card without a controller decision.
        hass.states.async_set(
            "climate.office",
            "heat",
            {
                **hass.states.get("climate.office").attributes,
                "current_temperature": 19.5,
                "hvac_action": "preheating",
            },
        )
        await expect(measured).to_have_text("19,5 °C")
        await expect(card.locator(".room-symbol")).to_have_accessible_name("En chauffe")
        mode = card.get_by_role("switch", name="Pilotage automatique · Bureau")
        await expect(mode).to_be_checked()
        await activate(mode)
        await expect(card.locator(".mode")).not_to_be_checked()
        await expect(card.locator(".reason")).to_have_text("Manuel")
        await expect(card.locator(".temperature-wave.heating")).to_be_visible()
        await open_room(panel, card)
        await expect(detail.locator(".day-bands.suspended")).to_be_visible()
        await page.keyboard.press("Escape")
        await expect(card.locator(".setpoint strong")).to_have_text("18 °C")
        await activate(mode)
        await expect(card.locator(".mode")).to_be_checked()
        await expect(card.locator(".suspended")).to_have_count(0)
        await expect(card.locator(".reason .source")).to_be_visible()
        await expect(mode).to_be_checked()
        manager = entry.runtime_data
        room = manager.config["rooms"][0]
        assert room["name"] == "Bureau"
        assert room["strategy"] == "heating"
        assert room["profiles"]["home"] == {
            "name": "Confort",
            "temperature": 21,
            "tolerance": 0,
            "icon": "mdi:white-balance-sunny",
            "color": "#e27521",
        }
        assert set(room["profiles"]) == {"home", "idle"}
        assert "assignments" not in room
        assert "advance" not in room
        assert room["climate"] == "climate.office" and room["contacts"] == [
            "binary_sensor.window"
        ]
        assert [rule["nom"] for rule in room["rules"]] == ["Présence", "Nouvelle règle"]
        assert room["rules"][1]["min_duration"] == 10
        assert room["rules"][1]["conditions"] == [
            {"condition": "numeric_state", "entity_id": "sensor.humidity", "above": 58},
            {
                "condition": "state",
                "entity_id": "schedule.internal",
                "attribute": "target",
                "state": "idle",
            },
        ]
        week = room["plans"][0]["week"]
        assert (
            week[0]
            == week[1]
            == [
                {"start": 420, "end": 480, "target": "home"},
                {"start": 480, "end": 540, "target": "idle"},
            ]
        )
        variant = room["plans"][1]
        assert variant["name"] == "Télétravail"
        assert variant["conditions"][0]["entity_id"] == "schedule.internal"
        assert variant["week"][0] == week[0]
        assert variant["week"][1] == week[1][:1]
        await panel.locator('nav a[href="/climate-manager/analysis"]').click()
        await panel.locator(".heat-view .room-name").click()
        await expect(panel.locator("ha-chart-base")).to_be_visible()
        await panel.get_by_role("button", name="Détail de la décision").click()
        result = panel.locator(".decision-result")
        await expect(result).to_be_visible()
        await expect(result).not_to_contain_text("climate.office")
        await expect(result.locator(".amount")).to_contain_text("°C")
        await expect(
            panel.locator(".decision-rules .rule-button").first
        ).to_contain_text("Télétravail")
        await panel.locator(".drawer").get_by_role("button", name="Fermer").click()
        await fits(panel, editing=False)
        await panel.locator('nav a[href="/climate-manager/config"]').click()
        await fits(panel, editing=False)
        async with page.expect_download() as downloaded:
            await click("Exporter YAML")
        download = await downloaded.value
        backup = tmp_path / download.suggested_filename
        await download.save_as(backup)
        assert backup.suffix == ".yaml"
        assert yaml.safe_load(backup.read_text()) == {
            "version": 7,
            "config": manager.config,
        }
        await panel.locator('nav a[href="/climate-manager/rooms"]').click()
        await expect(panel.locator(".schedules-view")).to_be_visible()
        await click("Ajouter une pièce")
        await click("Fermer")
        await expect(button("Enregistrer")).to_be_hidden()
        await panel.locator(".schedules-view .comparison-row").click()
        await expect(panel.locator(".room-settings")).to_be_visible()
        await expect(
            panel.locator("ha-dropdown-item").filter(
                has_text=re.compile("^(Ajouter une pièce|Pilotage)$")
            )
        ).to_have_count(0)
        await expect(button("Ajouter une pièce")).to_have_count(0)
        # Renaming a profile used by slots, conditions and rules keeps its key.
        await section("Confort")
        await delete_from_drawer(drawer)
        await panel.get_by_text("Remplacez d’abord ce profil", exact=False).wait_for()
        await panel.get_by_role("textbox", name="Nom du profil").fill("Journée")
        await click("Fermer")
        await expect(button("Nouvelle règle Journée · 21 °C")).to_be_visible()
        draft = await panel.evaluate("el => el.config.rooms[0]")
        assert draft["profiles"]["home"]["name"] == "Journée"
        assert draft["plans"] == room["plans"] and draft["rules"] == room["rules"]
        await click("Créer un profil")
        await panel.get_by_role("textbox", name="Nom du profil").fill("Sport")
        await click("Fermer")
        await panel.get_by_role("button", name="Sport").wait_for()
        await section("Pilotage")
        await room_name.fill("Nouveau")
        await click("Fermer")
        await expect(panel.get_by_text("repartira de zéro", exact=False)).to_be_hidden()
        await panel.locator('nav a[href="/climate-manager/overview"]').click()
        await expect(card.get_by_role("switch")).to_be_disabled()
        await expect(button("Enregistrer")).to_be_hidden()
        await expect(
            panel.get_by_text("Modifications en attente dans Pièces", exact=False)
        ).to_be_visible()
        await click("Reprendre")
        await expect(panel.locator(".room-settings")).to_contain_text("Nouveau")
        await expect(button("Enregistrer")).to_be_visible()
        await panel.locator('nav a[href="/climate-manager/overview"]').click()
        await open_settings(panel)
        await expect(button("Enregistrer")).to_be_visible()
        await section("Pilotage")
        # A concurrent save must warn the editor without overwriting local changes.
        await manager.replace(manager.revision, {**manager.config, "rooms": []})
        await panel.get_by_text(
            "Configuration modifiée ailleurs", exact=False
        ).wait_for()
        await expect(room_name).to_have_value("Nouveau")
        assert (await button("Recharger").bounding_box())["height"] < 65
        await click("Recharger")
        await dialog.get_by_role("button", name="Abandonner").click()
        await panel.get_by_text("Configurer le chauffage").wait_for()
        # Selecting a file, cancelling, and loading a draft must leave the controller alone.
        await click("Importer")

        async def upload():
            async with page.expect_file_chooser() as picker:
                await click("Importer YAML")
            await (await picker.value).set_files(backup)
            await expect(dialog).to_contain_text("climate.office")

        await upload()
        await dialog.get_by_role("button", name="Annuler").click()
        await dialog.wait_for(state="detached")
        await expect(button("Enregistrer")).to_be_hidden()
        await upload()
        await click("Charger le brouillon")
        await dialog.wait_for(state="detached")
        await fits(panel)
        assert manager.config["rooms"] == []
        assert await panel.evaluate("el => el.config.rooms") == [room]
        # The imported draft stays local until a single click on Save.
        await section("Pilotage")
        await expect(panel.locator("ha-form ha-switch")).to_have_count(0)
        await thermostat("Chambre", "climate.bedroom")
        await click("Fermer")
        assert manager.config["rooms"] == []
        await click("Enregistrer")
        await expect(dialog).to_have_count(0)
        await expect(button("Enregistrer")).to_be_hidden()
        await expect(panel.locator(".room-settings")).to_be_visible()
        await expect(page).to_have_url(url + "/climate-manager/rooms/" + room["id"])
        assert manager.config["rooms"][0]["climate"] == "climate.bedroom"
        assert not manager.ctrl.status[manager.config["rooms"][0]["id"]]["manual"]
        # Sunday in the browser, Monday at 00:30 in Home Assistant.
        await page.clock.set_fixed_time("2026-12-20T23:30:00Z")
        await panel.locator('nav a[href="/climate-manager/rooms"]').click()
        await panel.locator('nav a[href="/climate-manager/overview"]').click()
        await open_room(panel, card)
        # The replacement thermostat initially reports no target. The same
        # open sheet must recover its controls and local timeline on its own.
        await expect(detail.locator("ha-alert")).to_contain_text("indisponible")
        await expect(detail.locator(".timeline")).to_have_count(0)
        hass.states.async_set(
            "climate.bedroom",
            "heat",
            dict(hass.states.get("climate.office").attributes, friendly_name="Chambre"),
        )
        await expect(detail.locator(".room-control")).to_be_visible()
        await expect(detail.locator("ha-alert")).to_have_count(0)
        await expect(detail.locator(".timeline")).to_have_attribute(
            "aria-label", "Planning du jour · Standard · Lundi"
        )
        timeline = detail.locator(".timeline")
        cursor = await timeline.evaluate(
            'el => parseFloat(getComputedStyle(el).getPropertyValue("--now"))'
        )
        assert cursor == pytest.approx(30 / 14.4)
        offset, width = await timeline.evaluate("""el => [
            parseFloat(getComputedStyle(el, "::after").left), el.clientWidth
        ]""")
        assert offset == pytest.approx(width * 30 / 1440, abs=1)
        assert not errors
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 390)])
async def test_learning_panel(climate_server, monkeypatch, engine, width, tmp_path):
    from test_learning import rise
    from test_physics import train
    from test_solar import NOW, sunny_room

    from custom_components.climate_manager.thermal import Reading

    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:3]
    rooms[0].update(name="Séjour", rules=[])
    rooms[1].update(name="Chambre Émilie", rules=[])
    rooms[2].update(name="Chambre parentale", rules=[])
    for room in rooms[:2]:
        climate = room["climate"]
        hass.states.async_set(
            climate,
            "heat",
            {
                **hass.states.get(climate).attributes,
                "current_temperature": 18,
                "hvac_action": "idle",
            },
        )
    await manager.replace(0, {**manager.config, "rooms": rooms})
    await hass.async_block_till_done()
    hass.states.async_set(
        "sensor.garden",
        "5",
        {
            "device_class": "temperature",
            "unit_of_measurement": "°C",
            "friendly_name": "Sonde jardin",
        },
    )
    hass.states.async_set(
        "sensor.sunlight",
        "350",
        {
            "device_class": "irradiance",
            "unit_of_measurement": "W/m²",
            "friendly_name": "Soleil jardin",
        },
    )
    calls = asyncio.Queue()
    hass.services.async_register("climate", "set_temperature", calls.put)
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 870},
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
            color_scheme="dark" if width < 600 else "light",
        )
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(10000)
        panel = await open_panel(page, hass, url, path="/config")
        fields = (
            panel.locator("ha-card")
            .filter(has_text="Apprentissage thermique")
            .locator("ha-entity-picker")
        )
        await expect(fields).to_have_count(2)
        outdoor, solar = fields.first, fields.last
        await select_entity(outdoor, "Sonde jardin", mobile=width < 600)
        await expect(outdoor).to_have_js_property("value", "sensor.garden")
        await select_entity(solar, "Soleil jardin", mobile=width < 600)
        await expect(solar).to_have_js_property("value", "sensor.sunlight")
        await fits(panel)
        await panel.get_by_role("button", name="Enregistrer", exact=True).click()
        await expect(panel.locator('ha-button[slot="fab"]')).to_be_hidden()
        await expect(page).to_have_url(url + "/climate-manager/config")
        await expect(outdoor).to_have_js_property("value", "sensor.garden")
        assert manager.config["outdoor_temperature_sensor"] == "sensor.garden"
        assert manager.config["solar_irradiance_sensor"] == "sensor.sunlight"
        assert "water_temperature_sensor" not in manager.config
        await hass.async_block_till_done()
        model = manager.learning.models["room_0"]
        model.interrupt()
        for i in range(7):
            rise(model, int(time.time() // 86400) - 7 + i, 45)
        model.history["peaks"] = [
            {"time": time.time(), "gain": 0, "lag": 0, "overshoot": 0}
        ]
        model.history["cooling"] = [
            {"time": time.time(), "rate": 0.32, "air": 20, "outdoor": 5}
        ]
        second = manager.learning.models["room_1"]
        second.history["cooling"] = [{"time": time.time(), "rate": 0.16}]
        nav = panel.locator("hass-tabs-subpage nav")
        await nav.locator('a[href="/climate-manager/analysis"]').click()
        comparison = panel.locator(".heat-view")
        rooms_list = comparison.locator(".heat-row")
        icons = rooms_list.locator(".learning-status:visible")
        entries = panel.locator(".learning-entry > button")
        states = entries.locator(".learning-state strong")
        total = comparison.locator(".learning-total")
        back = panel.get_by_role("button", name="Toutes les pièces", exact=True)
        card = panel.locator(".thermal")
        close = panel.locator(".drawer").get_by_role("button", name="Fermer")
        pending = "Première mesure dès +0,5 °C ou 15 min de chauffe."
        help_text = entries.nth(1).locator("small")
        await expect(total).to_have_text("Apprentissage 1/3")
        await expect(icons).to_have_count(0)
        await total.click()
        await expect(states).to_have_text(["Terminé", "En attente", "En attente"])
        await expect(states.nth(1)).to_have_attribute("title", pending)
        gauges = entries.first.locator(".confidence-bars")
        await expect(gauges).to_have_count(2)
        await expect(gauges.first).to_have_accessible_name(
            "Chauffe · Confiance moyenne"
        )
        await expect(gauges.last).to_have_accessible_name(
            "Refroidissement · Confiance faible"
        )
        await expect(
            panel.locator(".learning-list .confidence-columns span")
        ).to_have_text(["Apprentissage", "Chauffe", "Refroidissement"])
        await expect(entries.last.locator(".confidence-bars.empty")).to_have_count(2)
        await expect(entries.last).to_be_in_viewport()
        if width < 600:
            await wait_for_sheet(panel)
        actions = panel.locator(".drawer-actions .learning-replay")
        recalculate_all = actions.get_by_role("button", name="Tout recalculer")
        await expect(recalculate_all).to_be_in_viewport()
        await expect(actions.locator("ha-button")).to_have_js_property(
            "appearance", "plain"
        )
        # Force overflow even with just three rooms. Only the list should move.
        assert await actions.evaluate("""footer => {
            const body = footer.closest(".drawer").querySelector(".detail");
            const list = body.querySelector(".learning-list");
            list.style.minHeight = "150vh";
            const before = footer.getBoundingClientRect().top;
            body.scrollTop = body.scrollHeight;
            const fixed = body.scrollTop > 0 && before === footer.getBoundingClientRect().top
                && before >= body.getBoundingClientRect().bottom;
            body.scrollTop = 0;
            list.style.removeProperty("min-height");
            return fixed;
        }""")
        await page.screenshot(path=tmp_path / "learning-list.png")
        await recalculate_all.click()
        await expect(actions.get_by_role("status")).to_contain_text("3 pièces traitées")
        assert all(m.last_recalculation for m in manager.learning.models.values())
        model.history["cooling_checks"] = [
            dict(
                time=1,
                phase="after_heat",
                error_30=0.25,
                bias_30=-0.25,
                arrival_error=12,
                arrival_bias=12,
            )
        ]
        model.history["steady_checks"] = [
            dict(time=2, phase="steady", error_30=0.05, bias_30=0.05)
        ]
        manager.learning.changed()
        info = panel.get_by_role("button", name="Diagnostic thermique · Séjour")
        diagnostic = panel.locator(".thermal-diagnostics")
        await info.click()
        await expect(recalculate_all).to_be_hidden()
        recalculate_room = actions.get_by_role("button", name="Recalculer", exact=True)
        reset = actions.get_by_role("button", name="Réinitialiser")
        await expect(actions.locator("ha-button")).to_have_text(
            ["Réinitialiser", "Recalculer"]
        )
        await expect(reset).to_be_enabled()
        await expect(recalculate_room).to_be_in_viewport()
        await expect(reset).to_be_in_viewport()
        assert await actions.evaluate("""footer => {
            const buttons = [...footer.querySelectorAll("ha-button")];
            const [left, right] = buttons.map(b => b.getBoundingClientRect());
            const bounds = footer.getBoundingClientRect();
            return buttons.every(b => b.appearance === "plain")
                && Math.abs(left.y - right.y) < 1 && left.right < right.left
                && Math.abs(left.left - bounds.left) < 1 && Math.abs(right.right - bounds.right) < 1;
        }""")

        async def recalculate_only(key):
            before = {
                k: m.last_recalculation for k, m in manager.learning.models.items()
            }
            await recalculate_room.click()
            await expect(actions.get_by_role("status")).to_contain_text(
                "Recalcul terminé"
            )
            assert [
                k
                for k, m in manager.learning.models.items()
                if m.last_recalculation is not before[k]
            ] == [key]

        await expect(
            diagnostic.locator(".diagnostic-title > span:first-of-type")
        ).to_have_text(["Chauffage", "Refroidissement"])
        levels = diagnostic.locator(".diagnostic-level")
        full_labels = ["Confiance moyenne", "Confiance faible"]
        await expect(levels).to_have_text(full_labels, use_inner_text=True)
        await expect(diagnostic.locator(".thermal-heating")).to_contain_text("7 sur 7")
        await expect(diagnostic.locator(".thermal-cooling")).to_contain_text("1 sur 1")
        heat_card = diagnostic.locator(".thermal-heating")
        cool_card = diagnostic.locator(".thermal-cooling")
        await expect(heat_card).to_contain_text("La chauffe anticipée est désactivée.")
        await expect(cool_card).to_contain_text(
            "La baisse de consigne suit le planning."
        )
        await expect(cool_card.locator(".diagnostic-extra")).to_be_hidden()
        await expect(cool_card.locator(".diagnostic-stats")).to_contain_text(
            "−0,32 °C/h"
        )
        await expect(
            heat_card.locator(".diagnostic-title .diagnostic-chevron")
        ).to_be_hidden()
        await page.screenshot(path=tmp_path / "diagnostic-summary.png")
        await cool_card.get_by_role("button", name="Détail des prévisions").click()
        await expect(heat_card.locator(".diagnostic-stats")).to_be_hidden()
        await expect(levels).to_have_text(
            ["Moyenne", "Confiance faible"], use_inner_text=True
        )
        await expect(
            heat_card.locator(".diagnostic-title .diagnostic-chevron")
        ).to_be_visible()
        await expect(cool_card.locator(".diagnostic-errors tbody td")).to_have_text(
            ["0,25 °C", "1", "12 min", "1"]
        )
        await expect(cool_card).to_contain_text("une seule vérification")
        await page.screenshot(path=tmp_path / "diagnostic-expanded.png")
        await cool_card.get_by_text("Données techniques", exact=True).click()
        await expect(cool_card.locator(".diagnostic-group:visible h4")).to_have_text(
            ["Après l’arrêt du chauffage", "Sens des écarts", "Mesures et recalcul"]
        )
        await expect(cool_card.locator(".diagnostic-replay")).to_be_visible()
        await expect(cool_card.locator(".thermal-bias").first).to_be_visible()
        await expect(diagnostic.locator(".thermal-cooling .thermal-bias")).to_have_text(
            ["Prévision trop basse (−0,25 °C)", "Heure prévue trop tard (+12 min)"]
        )
        phases = diagnostic.locator(".thermal-phases")
        await expect(phases.locator("td")).to_have_text(
            ["0,25 °C (1)", "0,05 °C (1)", "12 min (1)", "—"]
        )
        await expect(phases).to_be_visible()
        await phases.scroll_into_view_if_needed()
        await expect(reset).to_be_in_viewport()
        await expect(recalculate_room).to_be_in_viewport()
        assert await diagnostic.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
        await page.screenshot(path=tmp_path / "cooling-phases.png")
        await heat_card.locator(".diagnostic-title").click()
        await expect(levels).to_have_text(
            ["Confiance moyenne", "Faible"], use_inner_text=True
        )
        await expect(heat_card.locator(".diagnostic-extra")).to_be_visible()
        await expect(cool_card.locator(".diagnostic-extra")).to_be_hidden()
        await expect(cool_card.locator("details[open]")).to_have_count(0)
        await heat_card.locator(".diagnostic-more").click()
        await expect(levels).to_have_text(full_labels, use_inner_text=True)
        await expect(diagnostic.locator(".diagnostic-stats:visible")).to_have_count(2)
        help_toggle = diagnostic.get_by_text(
            "Comprendre les niveaux de confiance", exact=True
        )
        score_help = diagnostic.locator(".diagnostic-cards > details")
        scoring = score_help.get_by_text("La précision compte progressivement")
        await expect(scoring).to_be_hidden()
        await help_toggle.click()
        await expect(diagnostic.locator("details details")).to_have_count(0)
        await expect(score_help.get_by_text("Une barre indique")).to_be_visible()
        await expect(
            score_help.get_by_role("heading", name="Calcul du score")
        ).to_be_visible()
        await expect(scoring).to_be_visible()
        await expect(
            score_help.get_by_text("Les écarts en fin de période")
        ).to_be_visible()
        await page.screenshot(path=tmp_path / "confidence-levels.png")
        await help_toggle.click()
        await expect(scoring).to_be_hidden()
        del model.history["cooling_checks"], model.history["steady_checks"]
        await expect(panel.locator(".drawer")).to_have_count(1)
        await panel.get_by_role("button", name="Retour à la liste").click()
        await expect(states.first).to_have_text("Terminé")
        await expect(recalculate_all).to_be_in_viewport()
        await expect(actions.get_by_role("status")).to_contain_text("3 pièces traitées")
        await panel.get_by_role(
            "button", name="Diagnostic thermique · Chambre Émilie"
        ).click()
        await expect(diagnostic.locator(".thermal-heating")).to_contain_text(
            "Sans mesure"
        )
        await expect(diagnostic.locator(".thermal-cooling")).to_contain_text("0 sur 1")
        await recalculate_only("room_1")
        await reset.click()
        confirm = panel.locator("ha-dialog")
        await expect(confirm).to_have_js_property(
            "headerTitle", "Réinitialiser l’apprentissage de « Chambre Émilie » ?"
        )
        await confirm.get_by_role("button", name="Annuler").click()
        await expect(confirm).to_have_count(0)
        assert manager.learning.models["room_1"] is second
        await close.click()
        model.slow_heating = "slow"
        manager.learning.changed()
        await expect(icons).to_have_count(1)
        warning = comparison.get_by_role(
            "button", name="Séjour · Chauffe insuffisante", exact=True
        )
        await expect(warning).to_be_visible()
        name, badge, track, totals = await rooms_list.first.evaluate(
            """row => ['.room-label', '.learning-status', '.heat-track', '.totals']
                .map(s => row.querySelector(s).getBoundingClientRect().toJSON())"""
        )
        assert badge["width"] >= 44 and badge["height"] >= 44
        assert badge["right"] <= name["left"]
        assert badge["top"] < name["bottom"] and badge["bottom"] > name["top"]
        assert badge["bottom"] <= totals["top"]
        assert track["width"] > 100
        assert track["top"] >= totals["bottom"]
        await warning.click()
        await expect(states.first).to_have_text("Chauffe insuffisante")
        model.slow_heating = None
        manager.learning.changed()
        await expect(states.first).to_have_text("Terminé")
        await close.click()
        await expect(icons).to_have_count(0)
        await expect(card).to_have_count(0)
        await expect(
            comparison.get_by_role(
                "button", name=re.compile("^Séjour · Apprentissage terminé · ")
            )
        ).to_be_visible()
        await fits(panel, editing=False)
        await total.click()
        await entries.nth(1).click()
        row = card.locator(".thermal-room")
        status = card.locator(".thermal-header .live-reading")
        confidence = card.locator(".thermal-header .eta-confidence")
        reason = card.locator(".thermal-header ha-tooltip")
        sections = row.locator(".thermal-section")
        opened = row.locator('.thermal-section[aria-expanded="true"]')
        heating, cooling, inertia = [sections.nth(i) for i in range(3)]
        values = row.locator(".thermal-section > strong")
        labels = row.locator(".thermal-section > span:visible")
        titles = ["Chauffe", "Déperditions", "Inertie"]
        empty = ["—"] * 3
        details = row.get_by_role("button", name="Détails", exact=True)
        await expect(row.locator("footer ha-button")).to_have_text("Détails")
        await expect(row.locator("footer ha-icon-button")).to_have_count(0)
        await expect(row.locator('footer [slot="start"]')).to_have_js_property(
            "icon", "mdi:information-outline"
        )
        await expect(row.locator('footer [slot="end"]')).to_have_js_property(
            "icon", "mdi:arrow-right"
        )
        await expect(status).to_have_text("En direct")
        await expect(row.locator(":scope > .muted")).to_have_text(pending)
        await expect(sections).to_have_count(3)
        await expect(opened).to_have_count(0)
        await expect(values).to_have_text(empty)
        await expect(labels).to_have_text(titles)
        await expect(details).to_be_visible()
        await fits(panel, editing=False)
        await cooling.click()
        await expect(row.get_by_text("Baisse médiane observée")).to_be_visible()
        await expect(row.locator(".thermal-cooling .thermal-stat strong")).to_have_text(
            ["13 °C", "0,16 °C/h"]
        )
        await expect(card).not_to_contain_text("climate.")
        await expect(card).not_to_contain_text("sensor.")
        await fits(panel, editing=False)
        second.history["peaks"] = [
            {"time": time.time() - i * 3600, "gain": 0.7, "lag": 25, "overshoot": 0.5}
            for i in range(3)
        ]
        manager.learning.changed()
        await expect(values).to_have_text(empty)
        await expect(labels).to_have_text(titles)
        metrics = row.locator("#thermal-detail-inertia")
        await expect(metrics).to_be_hidden()
        await inertia.click()
        await expect(opened).to_have_count(1)
        await expect(metrics).to_be_visible()
        await expect(metrics).to_contain_text("+0,7 °C")
        await expect(metrics).to_contain_text("25 min")
        await expect(metrics).to_contain_text("+0,5 °C")
        await expect(metrics).not_to_contain_text("—")
        await back.click()
        await rooms_list.first.locator(".room-name").click()
        await expect(status).to_have_text("En direct")
        await expect(opened).to_have_count(0)
        await expect(values).to_have_text(["+2,67 °C/h", "—", "0 min"])
        await expect(labels).to_have_text(titles)
        await expect(row.locator(".thermal-section small")).to_have_text(
            ["°C/h", "min"]
        )
        await details.scroll_into_view_if_needed()
        await page.screenshot(path=tmp_path / "learning-card.png")
        await details.click()
        await expect(reset).to_be_enabled()
        await expect(recalculate_room).to_be_enabled()
        await expect(diagnostic).to_contain_text("Dernier recalcul sur 14 jours")
        await expect(diagnostic.locator(".diagnostic-replay strong")).to_have_text(
            ["Aucun cycle retrouvé", "Aucune mesure retrouvée"]
        )
        drawer = panel.locator(".drawer")
        await expect(drawer).to_have_accessible_name("Diagnostic thermique")
        if width < 600:
            await wait_for_sheet(panel)
        await expect(drawer).to_be_in_viewport()
        bounds = await drawer.bounding_box()
        if width < 600:
            assert bounds["width"] == pytest.approx(width, abs=1)
            assert bounds["y"] + bounds["height"] == pytest.approx(
                page.viewport_size["height"], abs=1
            )
        else:
            assert bounds["x"] > width / 2
        assert await diagnostic.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
        await page.screenshot(path=tmp_path / "diagnostics.png")
        await heat_card.locator(".diagnostic-more").click()
        await heat_card.get_by_text("Données techniques", exact=True).click()
        await expect(heat_card.locator(".diagnostic-replay")).to_be_visible()
        await expect(heat_card.get_by_text("Après l’arrêt du chauffage")).to_be_hidden()
        await recalculate_only("room_0")
        await expect(heat_card.locator(".diagnostic-replay")).to_be_visible()
        # Live updates must not reset scroll or replace the drawer.
        model.last_recalculation.update(
            recalculated=2,
            heating_found=3,
            cooling_recalculated=1,
            cooling_found=1,
            heating_skipped={"overlap": 1},
        )
        manager.learning.changed()
        await expect(diagnostic.locator(".diagnostic-replay strong")).to_have_text(
            ["2 sur 3 retrouvés", "1 sur 1 retrouvée"]
        )
        await expect(diagnostic.locator(".thermal-heating")).to_contain_text("7 sur 7")
        await expect(diagnostic.locator(".thermal-heating")).to_contain_text(
            "Périodes qui se chevauchent"
        )
        await expect(
            heat_card.get_by_text("Périodes qui se chevauchent")
        ).to_be_visible()
        await expect(heat_card.locator(".diagnostic-errors tbody th")).to_have_text(
            ["À 30 min", "Arrivée à la consigne", "Fin de chauffe"]
        )
        await expect(
            heat_card.locator(".diagnostic-errors td:last-child")
        ).to_have_text(["2", "2", "2"])
        await page.keyboard.press("Escape")
        await expect(diagnostic).to_have_count(0)
        await expect(opened).to_have_count(0)
        await expect(details).to_be_focused()
        await fits(panel, editing=False)
        await heating.click()
        tables = row.locator(".thermal-rates")
        await expect(tables).to_have_count(2)
        await expect(tables.first).to_be_visible()
        await expect(tables.last).to_be_hidden()
        await expect(tables.first).to_contain_text("Écart à la consigne")
        await expect(tables.first.locator("h3 small")).to_have_text("7 cycles")
        bands = tables.first.locator(".thermal-band")
        await expect(bands).to_have_count(4)
        await expect(bands.first.locator(":scope > :not(.thermal-bar)")).to_have_text(
            ["0 à 0,5 °C", "2,67 °C/h"]
        )
        await expect(bands.first.locator("span").first).to_have_attribute(
            "title", "7 cycles"
        )

        async def fractions(table):
            return await table.locator(".thermal-bar > span").evaluate_all(
                """bars => bars.map(b =>
                    b.getBoundingClientRect().width / b.parentElement.getBoundingClientRect().width)"""
            )

        assert await fractions(tables.first) == pytest.approx([1] * 4, abs=0.005)
        await cooling.click()
        await expect(opened).to_have_count(1)
        await expect(tables.first).to_be_hidden()
        await expect(tables.last).to_be_visible()
        assert await sections.evaluate_all("""buttons => buttons.every(b =>
            b.offsetTop === buttons[0].offsetTop && b.scrollWidth <= b.clientWidth + 1 &&
            b.getBoundingClientRect().bottom <= b.closest('.thermal-room')
                .querySelector('.thermal-panels').getBoundingClientRect().top)""")
        await expect(tables.last).to_contain_text("Écart intérieur / extérieur")
        await expect(tables.last).to_contain_text("10 à 15 °C")
        await expect(tables.last.locator("h3 small")).to_have_text("1 mesure")
        # A single cooling band uses the same scale as all four heating bands.
        assert await fractions(tables.last) == pytest.approx([0.12], abs=0.005)
        await expect(details).to_be_visible()
        await expect(card).not_to_contain_text("Eau")
        await expect(card).not_to_contain_text("Autres pièces")
        model.interrupt("Stabilisation de la règle commune")
        manager.learning.changed()
        pause = row.locator(".thermal-pause")
        await expect(pause).to_have_text(
            "Observation suspendue · Stabilisation de la règle commune"
        )
        await expect(pause).to_be_visible()
        await expect(status).to_have_text("En direct")
        await expect(opened).to_have_count(1)
        await fits(panel, editing=False)
        await expect(tables.last).to_be_visible()
        await heating.click()
        await expect(tables.last).to_be_hidden()
        await expect(tables.first).to_be_visible()
        await heating.click()
        await expect(opened).to_have_count(0)
        await expect(pause).to_be_visible()
        await fits(panel, editing=False)
        await back.click()
        await expect(total).to_have_text("Apprentissage 1/3")
        await total.click()
        await expect(states.first).to_have_text("Terminé")
        await expect(entries.first.locator("small")).to_contain_text(
            "Stabilisation de la règle commune"
        )
        await entries.first.click()
        await expect(status).to_have_text("En direct")
        await expect(opened).to_have_count(0)
        await expect(pause).to_be_visible()
        model.observe(Reading(time.time(), 18, 18, False))
        manager.learning.changed()
        await expect(pause).to_have_count(0)
        await heating.click()
        await fits(panel, editing=False)
        await expect(row).not_to_contain_text("Dernières chauffes")
        await expect(row.locator("details")).to_have_count(0)
        model.interrupt()
        now = time.time()
        model.observe(Reading(now - 1860, 18, 20, True))
        manager.learning.changed()
        await expect(row.locator(".thermal-eta")).to_contain_text("20 °C prévus vers")
        await expect(bands.first).to_be_visible()
        await expect(reason).to_contain_text("Confiance moyenne")
        await card.screenshot(path=tmp_path / "heat.png")
        model.observe(Reading(now, 18, 20, True))
        manager.learning.changed()
        await expect(row).to_contain_text("Chauffe insuffisante")
        await expect(row).to_contain_text("Vérifiez le circuit")
        await fits(panel, editing=False)
        # A long cooldown crosses midnight in HA's time zone.
        model.history["cooling"][0]["rate"] = 0.04
        model.observe(Reading(now + 1, 20, 19, False, 5))
        manager.learning.changed()
        eta = row.locator(".thermal-eta")
        arrival = datetime.fromtimestamp(now + 1 + 25 * 3600, ZoneInfo("Europe/Paris"))
        await expect(eta).to_contain_text("19 °C prévus vers")
        await expect(eta).to_contain_text("Refroidissement")
        await expect(eta).not_to_contain_text("Mesure à")
        await expect(reason).to_contain_text("Confiance faible")
        await expect(confidence.locator(".confidence-bars.low")).to_be_visible()
        await card.screenshot(path=tmp_path / "cooling-eta.png")
        await expect(eta.locator("strong")).to_contain_text(arrival.strftime("%H:%M"))
        await expect(eta.locator("strong small")).to_have_text(
            arrival.strftime("%d/%m")
        )
        await fits(panel, editing=False)
        model.observe(Reading(now + 60, 19, 19, False, 5))
        manager.learning.changed()
        await expect(eta).to_have_count(0)
        await expect(confidence).to_have_count(0)
        model.observe(Reading(now + 61, 20.8, 20.5, True))
        manager.learning.changed()
        await expect(eta).to_contain_text("Consigne dépassée de 0,3 °C")
        await expect(eta.locator("strong")).to_have_count(0)
        await expect(row).to_contain_text(
            "Retour à 20,5 °C non estimé pendant la chauffe."
        )
        await card.screenshot(path=tmp_path / "excess.png")
        await heating.click()
        await expect(opened).to_have_count(0)
        await details.click()
        await reset.click()
        await expect(confirm).to_have_js_property(
            "headerTitle", "Réinitialiser l’apprentissage de « Séjour » ?"
        )
        await confirm.get_by_role("button", name="Réinitialiser").click()
        await expect(actions.get_by_role("status")).to_have_text(
            "Apprentissage réinitialisé"
        )
        await expect(diagnostic.locator(".diagnostic-replay")).to_have_count(0)
        await expect(status).to_have_text("En direct")
        await expect(row.locator(":scope > .muted")).to_have_text(pending)
        await expect(values).to_have_text(empty)
        await expect(labels).to_have_text(titles)
        await expect(reset).to_be_visible()
        await expect(reset).to_be_disabled()
        await expect(recalculate_room).to_be_visible()
        await expect(recalculate_room).to_be_enabled()
        await close.click()
        await heating.click()
        assert manager.learning.models["room_1"] is second
        assert second.summary()["peaks"] == 3
        model = manager.learning.models["room_0"]
        model.interrupt()
        start = time.time() - 70 * 60
        model.observe(Reading(start, 18.3, 22, True))
        manager.learning.changed()
        await expect(row.locator(":scope > .muted")).to_have_count(0)
        await expect(card).not_to_contain_text("Variation")
        await expect(card).not_to_contain_text("En chauffe")
        model.observe(Reading(start + 6 * 60, 18.8, 22, True))
        manager.learning.changed()
        await expect(values).to_have_text(["+5,00 °C/h", "—", "—"])
        await expect(tables.first.locator("h3 small")).to_have_text("1 cycle")
        await fits(panel, editing=False)
        for minute, air in [(35, 19.5), (70, 20.5)]:
            model.observe(Reading(start + minute * 60, air, 22, True))
        manager.learning.changed()
        await expect(bands).to_have_count(5)
        await expect(bands.first).to_be_visible()
        await expect(tables.first.locator("h3 small")).to_have_text("1 cycle")
        assert await bands.evaluate_all(
            "rows => rows.every(b => b.firstElementChild.title === '1 cycle')"
        )
        await expect(values).to_have_text(["+1,90 °C/h", "—", "—"])
        await expect(row).not_to_contain_text("Dernières chauffes")
        model.observe(Reading(start + 71 * 60, 20.5, 22, False))
        manager.learning.changed()
        await expect(values).to_have_text(["+1,86 °C/h", "—", "—"])
        await expect(status).to_have_text("En direct")
        await expect(row).to_contain_text("En apprentissage")
        await expect(card).not_to_contain_text("La prévision s’affine")
        await fits(panel, editing=False)
        await back.click()
        await expect(total).to_have_text("Apprentissage 0/3")
        await total.click()
        day = int(time.time() // 86400) - 6
        # Five inconsistent cycles complete learning without a reliable forecast.
        for i, duration in enumerate((15, 30, 45, 75, 90)):
            rise(second, day + i, duration)
            manager.learning.changed()
            if i == 2:
                await expect(states.nth(1)).to_have_text("En cours")
                await expect(total).to_have_text("Apprentissage 0/3")
        await expect(states.nth(1)).to_have_text("Terminé")
        await expect(total).to_have_text("Apprentissage 1/3")
        for period in ("6 h", "7 j"):
            await close.click()
            await comparison.get_by_role("button", name=period, exact=True).click()
            await expect(comparison.locator(".selected")).to_have_text(period)
            await expect(total).to_have_text("Apprentissage 1/3")
            await total.click()
            await expect(states.nth(1)).to_have_text("Terminé")
        await expect(states.nth(1)).to_have_attribute(
            "title", re.compile("Confiance faible")
        )
        await expect(
            entries.nth(1).locator(".confidence-bars").first
        ).to_have_accessible_name("Chauffe · Confiance faible")
        # A single observation gives a tentative estimate from the room median.
        now = int(time.time() // 60) * 60 - 30
        second.history["cooling"] = [
            {"time": now - 3600, "rate": 0.22, "air": 19, "outdoor": 3.5}
        ]
        second.observe(Reading(now, 18.7, 18, False, 3.5))
        manager.learning.changed()
        await expect(help_text).to_have_text("")
        await entries.nth(1).click()
        await expect(status).to_have_text("En direct")
        arrival = datetime.fromtimestamp(
            now + 0.7 / 0.22 * 3600, ZoneInfo("Europe/Paris")
        )
        await expect(eta.locator("strong")).to_contain_text(arrival.strftime("%H:%M"))
        await expect(reason).to_contain_text("Confiance faible")
        await expect(row).not_to_contain_text("derniers 0,5 °C")
        await fits(panel, editing=False)
        # Losing the forecast should not bring back advice about heating.
        second.observe(Reading(now + 1, 18.7, 18, False, 18))
        manager.learning.changed()
        await expect(eta).to_have_count(0)
        await expect(row).not_to_contain_text("derniers 0,5 °C")
        second.interrupt()
        second.observe(Reading(time.time(), 18, 20, True))
        manager.learning.changed()
        await expect(eta).to_contain_text("20 °C prévus vers")
        await expect(eta).to_contain_text("En chauffe")
        await expect(confidence).to_have_accessible_name(
            "Confiance faible · La chauffe est irrégulière. Il manque des vérifications pour atteindre 50 points."
        )
        await confidence.scroll_into_view_if_needed()
        height = await card.evaluate("card => card.offsetHeight")
        await expect(reason).to_have_js_property("open", False)
        if width < 600:
            await confidence.tap()
        else:
            await confidence.hover()
        await expect(reason).to_have_js_property("open", True)
        assert await card.evaluate("card => card.offsetHeight") == height
        if width < 600:
            await status.tap()
        else:
            await page.mouse.move(1, 1)
            await expect(reason).to_have_js_property("open", False)
            await heating.focus()
            await page.keyboard.press("Shift+Tab")
            await expect(confidence).to_be_focused()
            await expect(reason).to_have_js_property("open", True)
            await page.keyboard.press("Escape")
        await expect(reason).to_have_js_property("open", False)
        await details.click()
        await expect(diagnostic.locator(".thermal-heating")).to_contain_text(
            "La chauffe est irrégulière. Il manque des vérifications pour atteindre 50 points."
        )
        second.history["heating"] = [
            dict(cycle, net_error=0.1001) for cycle in second.history["heating"]
        ]
        manager.learning.changed()
        heat_details = diagnostic.locator(".thermal-heating")
        await heat_details.locator(".diagnostic-more").click()
        end = heat_details.locator(".diagnostic-errors tr").filter(
            has_text="Fin de chauffe"
        )
        await expect(end.locator("td")).to_have_text(["0,1001 °C", "5"])
        await expect(heat_details).to_contain_text("0,1001 °C")
        await expect(heat_details).to_contain_text("Il manque des vérifications")
        await expect(heat_details).not_to_contain_text("Prévisions vérifiées")
        await heat_details.locator(".diagnostic-points").click()
        await expect(
            heat_details.get_by_text("La précision compte progressivement", exact=False)
        ).to_be_visible()
        await expect(diagnostic.locator(".thermal-heating")).to_contain_text(
            "Score de confiance"
        )
        await expect(reason).to_contain_text("Écart médian de 0,1001 °C")
        second.history["heating"] = [
            dict(cycle, net_error=0.4) for cycle in second.history["heating"]
        ]
        manager.learning.changed()
        await expect(diagnostic.locator(".thermal-heating")).to_contain_text(
            "L’écart médian en fin de période dépasse 0,25 °C."
        )
        await expect(diagnostic.locator(".thermal-heating")).to_contain_text("0,4 °C")
        await expect(diagnostic.locator(".thermal-cooling")).not_to_contain_text(
            "0,4 °C"
        )
        await close.click()
        await expect(confidence).to_have_accessible_name(
            "Confiance faible · Écart médian de 0,4 °C en fin de période "
            "(5 vérifications). Le seuil est de 0,25 °C."
        )
        second.interrupt()
        now = time.time()
        second.observe(Reading(now - 1800, 19.9, 20, True))
        second.observe(Reading(now, 19.9, 20, True))
        manager.learning.changed()
        await expect(row).to_contain_text("Maintien en température")
        await expect(row.locator(".thermal-eta")).to_have_count(0)
        await expect(status).to_have_text("En direct")
        await fits(panel, editing=False)
        stalled = manager.learning.models["room_2"]
        stalled.interrupt()
        for i in range(6):
            start = now - (6 - i) * 3600
            stalled.observe(Reading(start, 16.6, 17, True))
            stalled.observe(Reading(start + 900, 16.6, 17, i == 5))
        manager.learning.changed()
        await back.click()
        await expect(total).to_have_text("Apprentissage 1/3")
        await total.click()
        await expect(states.last).to_have_text("En cours")
        await entries.last.click()
        await expect(status).to_have_text("En direct")
        await expect(row).to_contain_text("Aucune montée en température mesurée.")
        await expect(values).to_have_text(["0,00 °C/h", "—", "—"])
        await expect(opened).to_have_count(0)
        await fits(panel, editing=False)
        trained = manager.learning.models["room_2"] = train()
        trained.observe(Reading(now, 20.5, 20.5, False, 5.5))
        trained.history["peaks"] = [
            dict(time=now - i * 3600, gain=g, lag=0, overshoot=0)
            for i, g in enumerate((0, 0, 0.2))
        ]
        manager.learning.changed()
        await expect(values).to_have_text(["+1,75 °C/h", "−0,75 °C/h", "10 min"])
        await expect(row.locator(".thermal-conditions")).to_have_count(0)
        assert await sections.evaluate_all(
            "tiles => tiles.every(t => t.offsetHeight <= 75)"
        )
        await expect(opened).to_have_count(0)
        await card.screenshot(path=tmp_path / "balance.png")
        await heating.click()
        await expect(row.get_by_text("Bilan à pleine puissance")).to_be_visible()
        await expect(row.locator(".thermal-heating .thermal-stat strong")).to_have_text(
            ["+2,50 °C/h", "−0,75 °C/h"]
        )
        await fits(panel, editing=False)
        await card.screenshot(path=tmp_path / "balance-heating.png")
        sunlit = manager.learning.models["room_2"] = sunny_room()
        sunlit.observe(Reading(NOW, 20.5, 20.5, False, 5.5, irradiance=450))
        manager.learning.changed()
        await expect(values.first).to_have_text("+2,65 °C/h")
        await expect(row.get_by_text("Apport solaire estimé")).to_be_visible()
        await expect(row.locator(".thermal-heating .thermal-stat strong")).to_have_text(
            ["+2,50 °C/h", "+0,90 °C/h", "−0,75 °C/h"]
        )
        await fits(panel, editing=False)
        await card.screenshot(path=tmp_path / "balance-sunlight.png")
        manager.learning.models["room_2"] = trained
        manager.learning.changed()
        await expect(values.first).to_have_text("+1,75 °C/h")
        await cooling.click()
        await expect(row.locator(".thermal-cooling .thermal-stat strong")).to_have_text(
            ["15 °C", "0,50 °C/h"]
        )
        await expect(tables.last.locator("h3 small")).to_have_text("12 mesures")
        await expect(opened).to_have_count(1)
        await fits(panel, editing=False)
        await card.screenshot(path=tmp_path / "balance-loss.png")
        await inertia.click()
        await expect(opened).to_have_count(1)
        await expect(metrics.locator(".thermal-response")).to_have_accessible_name(
            "63 % après 10 min, 86 % après 20 min, 95 % après 30 min"
        )
        curve = metrics.locator(".thermal-response polyline")
        # The marker is one time constant into a three-constant plot.
        assert await curve.evaluate(
            "line => [0,20,40,60].map(i => 100 - line.points.getItem(i).y)"
        ) == pytest.approx([0, 63.212, 86.466, 95.021], abs=0.001)
        assert await sections.evaluate_all(
            """buttons => buttons.every(b => b.scrollWidth <= b.clientWidth + 1 &&
                b.querySelector('strong').scrollWidth <= b.querySelector('strong').clientWidth + 1)"""
        )
        await expect(metrics.locator(".thermal-stat strong")).to_have_text(
            ["0 °C", "+0,2 °C", "0 °C"]
        )
        await card.screenshot(path=tmp_path / "balance-inertia.png")
        await inertia.click()
        await expect(opened).to_have_count(0)
        await fits(panel, editing=False)
        assert manager.revision == 2 and calls.empty()
        await nav.locator('a[href="/climate-manager/config"]').click()
        await outdoor.get_by_role("button", name="Effacer").click()
        await panel.get_by_role("button", name="Enregistrer", exact=True).click()
        await expect(panel.locator('ha-button[slot="fab"]')).to_be_hidden()
        await expect(page).to_have_url(url + "/climate-manager/config")
        await panel.locator('nav a[href="/climate-manager/overview"]').click()
        await expect(panel.locator(".compact")).to_have_count(3)
        assert "outdoor_temperature_sensor" not in manager.config
        assert manager.config["solar_irradiance_sensor"] == "sensor.sunlight"
        assert "water_temperature_sensor" not in manager.config
        assert calls.empty() and not errors
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 390)])
async def test_preheat_settings_and_history(climate_server, monkeypatch, engine, width):
    from custom_components.climate_manager.preheat import Attempt

    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    r = setup_rooms(hass)[0]
    r.update(rules=[])
    await manager.replace(0, {**manager.config, "rooms": [r]})
    await hass.async_block_till_done()
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
        )
        page.set_default_timeout(8000)
        panel = await open_panel(page, hass, url)
        await open_settings(panel)
        await panel.get_by_role("button", name="Pilotage").click()
        drawer = panel.locator(".drawer")
        await expect(drawer.get_by_text("Anticipation de la chauffe")).to_be_visible()
        await expect(drawer.get_by_text("Retour programmé")).to_have_count(0)
        await expect(drawer.get_by_text("Avance fixe")).to_have_count(0)
        advance = drawer.get_by_role("spinbutton", name="Avance maximale")
        await expect(advance).to_have_count(0)
        await drawer.locator("ha-switch").first.click()
        await drawer.locator("ha-switch").last.click()
        await expect(drawer).to_contain_text("30 min au maximum")
        await expect(advance).to_have_attribute("aria-valuenow", "2")
        await drawer.locator("ha-control-number-buttons .minus").click()
        await expect(advance).to_have_attribute("aria-valuenow", "1.5")
        await fits(panel)
        await panel.get_by_role("button", name="Fermer", exact=True).click()
        await expect(
            panel.get_by_text("Modifications non enregistrées")
        ).to_be_visible()
        await expect(panel.get_by_role("button", name="Pilotage")).to_contain_text(
            "1,5 h"
        )
        assert "preheat" not in manager.config["rooms"][0]
        await panel.get_by_role("button", name="Enregistrer", exact=True).click()
        await expect(panel.locator('ha-button[slot="fab"]')).to_be_hidden()
        await expect(panel.locator(".room-settings")).to_be_visible()
        await expect(page).to_have_url(url + "/climate-manager/rooms/room_0")
        saved = manager.config["rooms"][0]
        assert saved["prestop"] is True
        assert saved["preheat"] is True and saved["preheat_max"] == 1.5
        now = time.time()
        manager.learning.comfort[r["id"]].rows.append(
            Attempt(now - 600, 21, 45, now - 3300, "reached", now - 360)
        )
        await panel.locator('nav a[href="/climate-manager/analysis"]').click()
        await panel.locator(".heat-view .room-name").click()
        await panel.locator("button.thermal-heating").click()
        section = panel.locator(".thermal-comfort")
        await expect(section.locator(".comfort-row")).to_be_hidden()
        await section.locator("summary").click()
        await expect(section.locator(".comfort-row")).to_be_visible()
        manager.learning.changed()
        await expect(section).to_contain_text("4 min de retard")
        await expect(section).to_contain_text("100 %")
        await expect(section).to_contain_text("45 min")
        await expect(section.locator(".comfort-row")).to_be_visible()
        await fits(panel, editing=False)
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 390)])
async def test_room_has_no_learning_subscription(
    climate_server, monkeypatch, engine, width
):
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    r = setup_rooms(hass)[0]
    r.update(rules=[])
    r["plans"][0]["week"] = [[] for _ in range(7)]
    await manager.replace(0, {**manager.config, "rooms": [r]})
    frames = []
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
        )
        page.on(
            "websocket",
            lambda ws: ws.on("framesent", lambda msg: frames.append(json.loads(msg))),
        )
        panel = await open_panel(page, hass, url, path="/rooms/" + r["id"])
        await expect(
            panel.get_by_role("button", name=re.compile("^Pilotage"))
        ).to_be_visible()
        await expect(
            panel.get_by_role("button", name=re.compile("^Informations"))
        ).to_have_count(0)
        await manager.ctrl.async_mode(r["id"], True)
        await expect(panel.locator(".room-settings small")).to_have_text(
            "Pilotage manuel"
        )
        assert not any(
            isinstance(msg, dict)
            and msg.get("type")
            in ("climate_manager/learning", "history/stream", "climate_manager/save")
            for msg in frames
        )
        await manager.ctrl.async_mode(r["id"], False)
        await panel.locator('nav a[href="/climate-manager/overview"]').click()
        await expect(panel.locator(".reason")).to_have_text("Consigne inchangée")
        await expect(panel.locator(".setpoint strong")).to_have_text("18 °C")
        await expect(panel.locator(".mode")).to_be_checked()
        await panel.locator('nav a[href="/climate-manager/analysis"]').click()
        await panel.locator(".heat-view .room-name").click()
        await expect(panel.locator(".thermal-room")).to_have_count(1)
        await expect(panel.locator(".basis")).to_contain_text("Plage libre")
        await expect(panel.locator(".proof")).to_contain_text("Aucun ordre transmis")
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 390)])
async def test_common_editor(climate_server, monkeypatch, engine, width, tmp_path):
    """Use a native HA condition and a single bulk edit for different local IDs."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:3]
    rooms[1]["profiles"]["jour"] = rooms[1]["profiles"].pop("home")
    rooms[2]["profiles"].pop("home")
    for item in rooms:
        item["rules"] = []
    hass.states.async_set(
        "sensor.outside",
        "4",
        {"friendly_name": "Air jardin", "unit_of_measurement": "°C"},
    )
    await manager.replace(0, {"rooms": rooms, "common_rules": []})
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            has_touch=width < 600,
            is_mobile=width < 600,
            service_workers="block",
            locale="fr-FR",
        )
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        panel = await open_panel(page, hass, url, path="/config")
        drawer = panel.locator(".drawer")
        save = panel.get_by_role("button", name="Enregistrer", exact=True)
        close = drawer.get_by_role("button", name="Fermer", exact=True)
        await panel.get_by_role("button", name="Ajouter une règle commune").click()
        if width < 600:
            await wait_for_sheet(panel)
        await drawer.get_by_role("textbox", name="Nom de la règle").fill("Grand froid")
        await drawer.get_by_role("button", name="Ajouter une condition").click()
        await select_numeric_condition(page, mobile=width < 600)
        native = drawer.locator("ha-automation-condition")
        await select_entity(
            native.locator("ha-entity-picker").first, "Air jardin", mobile=width < 600
        )
        await native.get_by_role(
            "button", name="Entité Air jardin", exact=True
        ).wait_for()
        await native.get_by_role("spinbutton", name="Au-dessus de").fill("1")
        await close.click()
        await expect(
            drawer.get_by_text("Choisissez au moins une pièce.")
        ).to_be_visible()
        await drawer.locator("summary").filter(has_text="Pièces et consignes").click()

        def choices():
            return drawer.locator(".rule-settings details[open] ha-select")

        await choices().first.click()
        await choices().first.get_by_text("Confort", exact=True).last.click()
        await expect(choices()).to_have_count(1)
        exceptions = drawer.locator(".exceptions")
        await expect(exceptions.locator("ha-list-item-button")).to_have_count(1)
        await expect(exceptions).to_contain_text("Profil « Confort » absent")
        await fits(panel)
        await page.screenshot(path=tmp_path / "common.png")
        await expect(drawer.locator(".rule-settings summary")).to_have_count(2)
        await drawer.locator("summary").filter(has_text="Donnée indisponible").click()
        await drawer.get_by_text("Suspendre l’envoi des consignes").click()
        await expect(drawer.get_by_role("button", name="Éditeur JSON")).to_be_visible()
        await expect(drawer.get_by_text("Programmer un retour")).to_have_count(0)
        assert not manager.config["common_rules"]
        await drawer.get_by_role("button", name="Enregistrer", exact=True).click()
        await expect(drawer).to_have_count(0)
        await expect(save).to_be_hidden()
        await panel.locator('nav a[href="/climate-manager/config"]').click()
        await expect(panel.locator(".common-rules")).to_contain_text(
            "2 pièces · Confort"
        )
        await page.screenshot(path=tmp_path / "saved.png")
        (rule,) = manager.config["common_rules"]
        assert (
            rule["targets"] == {"room_0": "home", "room_1": "jour"}
            and rule["required"]
            and "resume" not in rule
        )
        assert rule["profile_group"] == {
            "profile": "Confort",
            "rooms": ["room_0", "room_1", "room_2"],
        }
        assert "return_entity" not in rule
        assert manager.ctrl.status["room_0"]["source"] == "common"
        assert manager.ctrl.status["room_2"]["source"] == "schedule"
        await panel.locator('nav a[href="/climate-manager/analysis"]').click()
        await panel.locator(".heat-view .comparison-row").first.click()
        await panel.get_by_role("button", name="Détail de la décision").click()
        await expect(panel.locator(".decision-rules .rule-button")).to_contain_text(
            "Grand froid"
        )
        await expect(panel.locator(".decision-rules .rule-info")).to_contain_text(
            "18 °C → 21 °C"
        )
        await panel.locator(".drawer").get_by_role("button", name="Fermer").click()
        await panel.locator('nav a[href="/climate-manager/config"]').click()
        await panel.get_by_role("button", name="Grand froid").click()
        await drawer.locator("summary").filter(has_text="Pièces et consignes").click()
        await expect(exceptions).to_contain_text("Profil « Confort » absent")
        await exceptions.get_by_role("button", name="Ajouter", exact=True).click()
        await exceptions.locator("ha-dropdown-item").filter(has_text="Bureau 1").click()
        dialog = panel.locator("ha-dialog")
        await dialog.get_by_text("Ne pas appliquer", exact=True).click()
        await page.screenshot(path=tmp_path / "exclude.png")
        await dialog.get_by_role("button", name="Choisir").click()
        await expect(dialog).to_have_count(0)
        await expect(exceptions).to_contain_text("Ne pas appliquer")

        # A missing profile follows the new common choice. An explicit skip sticks.
        await choices().click()
        await choices().get_by_text("Éco", exact=True).last.click()
        await expect(exceptions.locator("ha-list-item-button")).to_have_count(1)
        await expect(exceptions).to_contain_text("Bureau 1")
        await exceptions.locator("ha-list-item-button").click()
        await dialog.get_by_text("Température fixe", exact=True).click()
        await expect(dialog.locator("ha-control-number-buttons")).to_be_visible()
        await dialog.get_by_role("button", name="Annuler").click()
        await expect(dialog).to_have_count(0)
        await expect(exceptions).to_contain_text("Ne pas appliquer")
        await exceptions.locator("ha-list-item-button").click()
        await dialog.get_by_text("Profil commun · Éco", exact=True).click()
        await dialog.get_by_role("button", name="Choisir").click()
        await expect(dialog).to_have_count(0)
        await expect(exceptions.locator("ha-list-item-button")).to_have_count(0)
        await expect(drawer).to_contain_text("3 pièces sur 3")
        await exceptions.get_by_role("button", name="Ajouter une exception").click()
        await exceptions.locator("ha-dropdown-item").filter(has_text="Bureau 1").click()
        await dialog.get_by_text("Température fixe", exact=True).click()
        await dialog.get_by_role("button", name="Choisir").click()
        await expect(dialog).to_have_count(0)
        await expect(exceptions).to_contain_text("Température fixe · 19 °C")
        await close.click()
        await save.click()
        await expect(save).to_be_hidden()
        (rule,) = manager.config["common_rules"]
        assert rule["targets"] == {"room_0": "idle", "room_1": 19, "room_2": "idle"}
        assert rule["profile_group"]["rooms"] == ["room_0", "room_2"]
        await panel.locator('nav a[href="/climate-manager/config"]').click()
        await panel.get_by_role("button", name="Grand froid").click()
        await delete_from_drawer(drawer)
        await expect(save).to_be_visible()
        assert manager.config["common_rules"] == [rule]
        await save.click()
        await expect(save).to_be_hidden()
        assert not manager.config["common_rules"] and not errors
        await browser.close()


async def switch_rule_editor(drawer, label):
    header = drawer.locator("ha-dialog-header")
    menu = header.get_by_role("button", name="Options de l’éditeur de règle")
    await expect(menu).to_be_in_viewport(ratio=1)
    await menu.click()
    await header.locator("ha-dropdown-item").filter(has_text=label).click()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 390)])
async def test_migrated_conditions(
    climate_server, monkeypatch, engine, width, tmp_path
):
    """An upgraded rule remains editable in native, JSON and YAML views."""
    from custom_components.climate_manager.formats import upgrade_config

    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    rooms = setup_rooms(hass)[:2]
    for room in rooms:
        room["rules"] = []
        room["profiles"]["idle"]["name"] = "Vacances"
    mode = "input_select.mode"
    entity = "input_datetime.back"
    hass.states.async_set(
        mode, "Absent", {"friendly_name": "Mode", "options": ["Présent", "Absent"]}
    )
    rule = {
        "nom": "Vacances",
        "conditions": [{"condition": "state", "entity_id": mode, "state": "Absent"}],
        "targets": {r["id"]: "idle" for r in rooms},
        "return_entity": entity,
        "required": True,
    }

    manager = entry.runtime_data
    await manager.replace(0, upgrade_config({"rooms": rooms, "common_rules": [rule]}))
    migrated = manager.config["common_rules"][0]
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            locale="fr-FR",
            timezone_id="America/Los_Angeles",
            has_touch=width < 600,
            is_mobile=width < 600,
            service_workers="block",
        )
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(10000)
        panel = await open_panel(page, hass, url, path="/config")
        item = panel.locator(".common-rules .rule-list ha-list-item-button")
        await expect(item).to_contain_text("Vacances")
        await item.click()
        drawer = panel.locator(".drawer")
        await expect(drawer.locator(".return-condition")).to_have_count(0)
        native = drawer.locator("ha-automation-condition").get_by_role("heading")
        await expect(native).to_have_count(2)
        await expect(native.first).to_contain_text("Avant la date de retour")
        await expect(drawer.locator("summary")).to_have_count(2)
        await fits(panel)
        await drawer.get_by_role("button", name="Éditeur JSON").click()
        await expect(drawer.locator(".conditions .cm-content")).to_contain_text(entity)
        await expect(drawer.locator(".conditions .cm-content")).to_contain_text(mode)
        await drawer.get_by_role("button", name="Éditeur Home Assistant").click()
        await expect(native).to_have_count(2)
        await switch_rule_editor(drawer, "Modifier en YAML")
        content = drawer.locator(".rule-yaml .cm-content")
        await expect(content).to_contain_text("value_template: |-")
        await expect(content).to_contain_text(entity)
        await drawer.screenshot(path=tmp_path / "migrated-yaml.png")
        await content.click()
        await page.keyboard.press("Control+Home")
        await page.keyboard.insert_text("# Vacances\n")
        await switch_rule_editor(drawer, "Modifier visuellement")
        await expect(native).to_have_count(2)
        await expect(native.first).to_contain_text("Avant la date de retour")
        duration = drawer.get_by_role("spinbutton", name="Durée minimale")
        await expect(duration).to_have_value("0")
        await duration.fill("10")
        await fits(panel)
        await drawer.screenshot(path=tmp_path / "common-duration.png")
        missing = drawer.locator("summary").filter(has_text="Donnée indisponible")
        await expect(missing).to_contain_text("Suspendre l’envoi des consignes")
        await missing.click()
        await expect(drawer.get_by_role("radio").last).to_be_checked()
        await expect(drawer.get_by_text("Ce choix s’applique")).to_be_visible()
        await drawer.get_by_role("button", name="Fermer").click()
        assert "min_duration" not in manager.config["common_rules"][0]
        save = panel.get_by_role("button", name="Enregistrer", exact=True)
        await save.click()
        await expect(save).to_be_hidden()
        saved = manager.config["common_rules"][0]
        assert saved["conditions"] == migrated["conditions"]
        assert saved["targets"] == migrated["targets"]
        assert saved["min_duration"] == 10 and "return_entity" not in saved
        assert not errors
        await browser.close()


@pytest.mark.asyncio
async def test_common_profile_created_then_renamed(climate_server, monkeypatch):
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:3]
    for room in rooms:
        room["rules"] = []
    del rooms[1]["profiles"]["home"]
    common = {
        "nom": "Matin",
        "conditions": [
            {"condition": "state", "entity_id": "input_boolean.work", "state": "on"}
        ],
        "targets": {"room_0": "home"},
        "profile_group": {"profile": "Confort", "rooms": ["room_0", "room_1"]},
    }
    hass.states.async_set("input_boolean.work", "on")
    await manager.replace(0, {"rooms": rooms, "common_rules": [common]})
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = await browser.new_page(
            viewport={"width": 1280, "height": 812},
            locale="fr-FR",
            service_workers="block",
        )
        page.set_default_timeout(10000)
        panel = await open_panel(page, hass, url, path="/rooms/room_1")
        drawer = panel.locator(".drawer")
        save = panel.get_by_role("button", name="Enregistrer", exact=True)

        async def edit(name):
            await drawer.get_by_role("textbox", name="Nom du profil").fill(name)
            await drawer.get_by_role("button", name="Fermer", exact=True).click()
            await save.click()
            await expect(save).to_be_hidden()
            return manager.config["common_rules"][0]

        await panel.get_by_role("button", name="Créer un profil").click()
        await increase_setpoint(drawer).click()
        await increase_setpoint(drawer).click()
        rule = await edit("confort")
        assert rule["targets"] == {"room_0": "home", "room_1": "confort"}
        assert manager.ctrl.status["room_1"]["source"] == "common"
        assert manager.ctrl.status["room_2"]["source"] == "schedule"
        await panel.locator(".profile").filter(has_text="confort").click()
        rule = await edit("Lecture")
        assert rule["profile_group"]["rooms"] == ["room_0"]
        assert rule["targets"]["room_1"] == "confort"
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 320)])
async def test_manual_policy_and_countdown(
    climate_server, monkeypatch, engine, width, tmp_path
):
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    r = setup_rooms(hass)[0]
    await manager.replace(0, {**manager.config, "rooms": [r]})
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
            locale="fr-FR",
        )
        page.set_default_timeout(10000)
        panel = await open_panel(page, hass, url)
        await open_settings(panel)
        await panel.get_by_role("button", name="Pilotage").click()
        drawer = panel.locator(".drawer")
        duration = drawer.get_by_role("spinbutton", name="Durée (min)")
        await expect(drawer.locator("ha-radio-group")).to_have_js_property(
            "value", "next"
        )
        await expect(duration).to_have_count(0)
        await drawer.get_by_text("Pendant une durée définie").click()
        await duration.fill("45")
        await page.screenshot(path=tmp_path / "duration.png")
        await fits(panel)
        await drawer.get_by_text("Jusqu’au retour en Auto", exact=True).click()
        await expect(duration).to_have_count(0)
        await drawer.get_by_text("Pendant une durée définie").click()
        await expect(duration).to_have_value("45")
        await drawer.get_by_role("button", name="Fermer", exact=True).click()
        assert "manual_duration" not in manager.config["rooms"][0]
        save = panel.get_by_role("button", name="Enregistrer", exact=True)
        await save.click()
        await expect(save).to_be_hidden()
        assert manager.config["rooms"][0]["manual_duration"] == 45
        await panel.locator('nav a[href="/climate-manager/overview"]').click()
        card = panel.locator("ha-card.compact").first
        await card.locator(".mode").click()
        timer = card.locator(".reason time")
        await expect(timer).to_be_visible()
        await expect(timer).to_have_text(re.compile(r"4[45]:[0-5]\d"))
        await expect(timer).not_to_have_text(await timer.inner_text())
        await fits(panel, editing=False)
        await page.screenshot(path=tmp_path / "countdown.png")
        detail = await open_room(panel, card)
        await expect(detail.locator(".wait")).to_contain_text("Retour en Auto dans")
        await expect(detail.locator(".wait time")).to_have_text(
            re.compile(r"4[45] min \d+ s")
        )
        await expect(detail.locator(".source")).to_contain_text("Planning en pause")
        await page.keyboard.press("Escape")
        await expect(detail).to_have_count(0)
        await panel.evaluate("""p => {
            p.navigate(1,0);
            p.edit(() => p.config.rooms[0].profiles.home.temperature = 22);
            p.navigate(0);
        }""")
        await expect(timer).to_have_text(re.compile(r"4[45]:[0-5]\d"))
        await expect(timer).not_to_have_text(await timer.inner_text())
        await expect(card.locator(".mode")).to_have_js_property("disabled", True)
        detail = await open_room(panel, card)
        await expect(detail.locator(".timeline")).to_have_count(0)
        await page.keyboard.press("Escape")
        await expect(detail).to_have_count(0)
        await timer.evaluate("t => t.dataset.until = 0")
        await expect(timer).to_be_hidden()
        await panel.evaluate("p => p.reload()")
        await panel.get_by_role("button", name="Abandonner").click()
        await expect(timer).to_be_visible()
        await expect(card.locator(".mode")).to_have_js_property("disabled", False)
        await card.locator(".mode").click()
        await expect(timer).to_have_count(0)
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 390)])
async def test_rule_switches(climate_server, monkeypatch, engine, width, tmp_path):
    """Both switches edit the draft. Disabled rules can still be opened."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    room = setup_rooms(hass)[0]
    key = room["id"]
    conditions = [{"condition": "state", "entity_id": "switch.plug_0", "state": "on"}]
    hass.states.async_set("switch.plug_0", "on")
    common = [
        {"nom": "Vacances", "conditions": conditions, "targets": {key: 18}},
        {"nom": "Absence", "conditions": conditions, "targets": {key: 19}},
        {"nom": "Nuit", "conditions": [], "targets": {}, "enabled": False},
    ]
    room["rules"] = [
        {
            "nom": "Séchage du linge de la maison",
            "conditions": conditions,
            "temperature": 19,
        },
        {"nom": "Télétravail", "conditions": conditions, "profil": "home"},
    ]
    await manager.replace(0, {"rooms": [room], "common_rules": common})
    mobile = width < 600
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            locale="fr-FR",
            is_mobile=mobile,
            has_touch=mobile,
            service_workers="block",
            color_scheme="dark" if mobile else "light",
        )
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        panel = await open_panel(page, hass, url, path="/config")
        # HA loads the frontend on a cold browser. Time the interactions separately.
        page.set_default_timeout(8000)
        save = panel.get_by_role("button", name="Enregistrer", exact=True)
        items = panel.locator(".rule-list ha-list-item-button")
        drawer = panel.locator(".drawer")
        nav = panel.locator("hass-tabs-subpage nav")
        incomplete = panel.get_by_role("switch", name="Activer la règle · Nuit")
        await items.last.locator("ha-switch").click()
        await expect(incomplete).not_to_be_checked()
        await expect(save).to_be_hidden()
        await expect(panel.locator("main > ha-alert")).to_contain_text(
            "au moins une condition"
        )

        async def disable(name, scope):
            switch = panel.get_by_role("switch", name="Activer la règle · " + name)
            await expect(switch).to_be_checked()
            if mobile:
                await items.first.locator("ha-switch").tap()
            else:
                await items.first.locator("ha-switch").click()
            await expect(switch).not_to_be_checked()
            await expect(drawer).to_have_count(0)
            await expect(items.first).to_have_class("inactive")
            await expect(save).to_be_visible()
            assert manager.revision == 1
            await fits(panel)
            await panel.locator(".rule-list").screenshot(
                path=tmp_path / (scope + ".png")
            )
            await items.first.click()
            await expect(
                drawer.get_by_role("textbox", name="Nom de la règle")
            ).to_have_value(name)
            await expect(drawer.locator("summary")).to_have_count(2)
            await expect(drawer.get_by_text("Règle activée")).to_have_count(0)
            await (
                drawer.locator("summary").filter(has_text="Donnée indisponible").click()
            )
            choices = drawer.get_by_role("radio")
            await expect(choices.first).to_be_checked()
            if scope == "local":
                await drawer.get_by_text("Suspendre l’envoi des consignes").click()
                await expect(choices.last).to_be_checked()
                await fits(panel)
                await drawer.screenshot(path=tmp_path / "missing.png")
                missing = drawer.locator("summary").filter(
                    has_text="Donnée indisponible"
                )
                await missing.click()
                await expect(missing).to_contain_text("Suspendre l’envoi des consignes")
            await drawer.get_by_role("button", name="Fermer").click()
            await expect(switch).not_to_be_checked()

        await disable("Vacances", "common")
        await nav.locator('a[href="/climate-manager/rooms"]').click()
        await panel.locator(".schedules-view .comparison-row").first.click()
        await disable("Séchage du linge de la maison", "local")
        assert manager.ctrl.status[key]["rule"] == "Séchage du linge de la maison"
        assert manager.ctrl.analysis[key]["common_name"] == "Vacances"
        await save.click()
        await expect(save).to_be_hidden()
        assert manager.ctrl.status[key]["rule"] == "Télétravail"
        assert manager.ctrl.analysis[key]["common_name"] == "Absence"
        local = manager.config["rooms"][0]["rules"][0]
        assert not local["enabled"] and local["required"]
        await nav.locator('a[href="/climate-manager/analysis"]').click()
        await panel.locator(".heat-view .room-name").click()
        await panel.get_by_role("button", name="Détail de la décision").click()
        checks = panel.locator(".decision-rules .rule-button")
        await expect(checks).to_have_count(2)
        await expect(checks).to_contain_text(["Absence", "Télétravail"])
        await expect(checks.locator(".priority")).to_have_text(["2", "2"])
        await panel.locator(".drawer").get_by_role("button", name="Fermer").click()
        await nav.locator('a[href="/climate-manager/config"]').click()
        switch = panel.get_by_role("switch", name="Activer la règle · Vacances")
        await expect(switch).not_to_be_checked()
        await switch.press("Space")
        await expect(switch).to_be_checked()
        await expect(switch).to_be_focused()
        await expect(drawer).to_have_count(0)
        await save.click()
        await expect(save).to_be_hidden()
        assert manager.ctrl.analysis[key]["common_name"] == "Vacances"
        # A first edit from the switch refreshes the header without remounting the list.
        await nav.locator('a[href="/climate-manager/rooms"]').click()
        await panel.locator(".schedules-view .comparison-row").first.click()
        await items.first.locator("ha-switch").click()
        header = panel.locator(".room-settings")
        await expect(header.locator(".sheet-picker small")).to_have_text(
            "Modifications non enregistrées"
        )
        await header.get_by_role("button", name="Options de la pièce").click()
        await expect(header.get_by_text("Annuler les modifications")).to_be_visible()
        assert not errors
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("width", [1280, 390])
async def test_drag_rules(climate_server, monkeypatch, width):
    """Move both lists by their handles. Only Save can change the decision."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    r = setup_rooms(hass)[0]
    key = r["id"]
    conditions = [{"condition": "state", "entity_id": "switch.plug_0", "state": "on"}]
    hass.states.async_set("switch.plug_0", "on")
    common = [
        {"nom": "Absence", "conditions": conditions, "targets": {key: 18}},
        {"nom": "Invités", "conditions": conditions, "targets": {key: 21}},
    ]
    r["rules"] = [
        {"nom": "Télétravail", "conditions": conditions, "profil": "home"},
        {
            "nom": "Séchage du linge de la maison",
            "conditions": conditions,
            "temperature": 19,
        },
    ]
    await manager.replace(0, {"rooms": [r], "common_rules": common})
    await hass.async_block_till_done()
    mobile = width < 600
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            is_mobile=mobile,
            has_touch=mobile,
            service_workers="block",
        )
        page.set_default_timeout(8000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        panel = await open_panel(page, hass, url, path="/config")
        save = panel.get_by_role("button", name="Enregistrer", exact=True)
        items = panel.locator(".rule-list ha-list-item-button")
        handles = items.locator(".rule-handle")

        async def move_last(name):
            await expect(handles).to_have_count(2)
            await panel.locator(".rule-list").scroll_into_view_if_needed()
            await expect(handles.last).to_be_in_viewport(ratio=1)
            await expect(handles.first).to_be_in_viewport(ratio=1)
            # Sortable is loaded asynchronously by the native HA element.
            await page.wait_for_function(
                "el => !!el._sortable",
                arg=await panel.locator("ha-sortable").element_handle(),
            )
            # Raw pointer coordinates bypass Playwright's stability and hit checks.
            await handles.last.click(trial=True)
            start, end = (
                await handles.last.bounding_box(),
                await handles.first.bounding_box(),
            )
            # Grab the handle itself, outside the nested HA icon's shadow root.
            x = start["x"] + start["width"] - 5
            y = start["y"] + start["height"] / 2
            target = end["y"] + 5
            if mobile:
                session = await page.context.new_cdp_session(page)

                async def touch(kind, top=None):
                    await session.send(
                        "Input.dispatchTouchEvent",
                        {
                            "type": kind,
                            "touchPoints": [] if top is None else [{"x": x, "y": top}],
                        },
                    )

                await touch("touchStart", y)
                for i in range(1, 13):
                    await touch("touchMove", y + (target - y) * i / 12)
                await touch("touchEnd")
                await session.detach()
            else:
                await page.mouse.move(x, y)
                await page.mouse.down()
                await page.mouse.move(x, target, steps=14)
                # Let HA move the dragged row before releasing the mouse.
                await expect(items.first).to_have_js_property("headline", name)
                await page.mouse.up()
            await expect(items.first).to_have_js_property("headline", name)
            await expect(panel.locator(".drawer")).to_have_count(0)
            await expect(save).to_be_visible()
            assert manager.revision == 1
            await items.first.click()
            drawer = panel.locator(".drawer")
            await expect(
                drawer.get_by_role("textbox", name="Nom de la règle")
            ).to_have_value(name)
            await expect(drawer.get_by_text("Priorité", exact=True)).to_have_count(0)
            await drawer.get_by_role("button", name="Fermer", exact=True).click()

        await move_last("Invités")
        await panel.locator('nav a[href="/climate-manager/rooms"]').click()
        await panel.locator(".schedules-view .comparison-row").first.click()
        await move_last("Séchage du linge de la maison")
        assert manager.ctrl.status[key]["target"] == 21
        await save.click()
        await expect(save).to_be_hidden()
        assert manager.revision == 2
        assert manager.config["common_rules"] == common[::-1]
        assert manager.config["rooms"][0]["rules"] == r["rules"][::-1]
        assert manager.ctrl.status[key]["target"] == 19
        assert manager.ctrl.analysis[key]["common_name"] == "Invités"
        await panel.locator('nav a[href="/climate-manager/analysis"]').click()
        await panel.locator(".heat-view .room-name").click()
        await expect(panel.locator(".explanation")).to_contain_text("Pourquoi 19 °C")
        await expect(panel.locator(".explanation")).to_contain_text("Séchage du linge")
        await panel.get_by_role("button", name="Détail de la décision").click()
        result = panel.locator(".decision-result")
        await expect(result).to_contain_text("Séchage du linge")
        await expect(result.locator(".amount")).to_have_text("19 °C")
        await fits(panel, editing=False)
        assert not errors
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 390)])
async def test_rule_yaml_editor(climate_server, monkeypatch, engine, width, tmp_path):
    """Edit a common rule and create a local rule without touching the live config."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:2]
    common = {
        "nom": "Éco",
        "conditions": [
            {"condition": "state", "entity_id": "switch.plug_0", "state": "on"}
        ],
        "targets": {"room_0": "home", "room_1": 18.5},
        "profile_group": {"profile": "Confort", "rooms": ["room_0"]},
        "min_duration": 3,
    }
    await manager.replace(0, {"rooms": rooms, "common_rules": [common]})
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            has_touch=width < 600,
            is_mobile=width < 600,
            service_workers="block",
            locale="fr-FR",
        )
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        panel = await open_panel(page, hass, url, path="/config")
        drawer = panel.locator(".drawer")
        yaml_editor = drawer.locator("ha-code-editor.rule-yaml")
        content = yaml_editor.locator(".cm-content")
        name = drawer.get_by_role("textbox", name="Nom de la règle")
        close = drawer.get_by_role("button", name="Fermer", exact=True)
        save = panel.get_by_role("button", name="Enregistrer", exact=True)

        async def replace(text):
            await content.click()
            await page.keyboard.press("Control+a")
            await page.keyboard.insert_text(text)
            await expect(content).to_contain_text(text.splitlines()[0])

        await panel.locator(".common-rules .rule-list ha-list-item-button").click()
        await name.fill("Congés")
        await switch_rule_editor(drawer, "Modifier en YAML")
        await expect(content).to_contain_text("nom: Congés")
        await expect(content).to_contain_text("room_1: 18.5")
        await expect(content).to_contain_text("min_duration: 3")
        await fits(panel)
        await drawer.screenshot(path=tmp_path / "rule-yaml.png")
        await replace("nom: [incomplet")
        await close.click()
        await expect(drawer.locator("ha-alert")).to_contain_text("YAML invalide")
        await expect(content).to_contain_text("incomplet")
        await replace("nom: Test\nnom: Doublon")
        await switch_rule_editor(drawer, "Modifier visuellement")
        await expect(drawer.locator("ha-alert")).to_contain_text("Clé YAML en double")
        await expect(content).to_contain_text("Doublon")
        assert manager.revision == 1
        updated = dict(common, nom="Absence", min_duration=2)
        await replace(yaml.safe_dump(updated, allow_unicode=True, sort_keys=False))
        await switch_rule_editor(drawer, "Modifier visuellement")
        await expect(name).to_have_value("Absence")
        await expect(
            drawer.get_by_role("spinbutton", name="Durée minimale")
        ).to_have_value("2")
        await close.click()
        await expect(save).to_be_visible()
        assert manager.config["common_rules"] == [common]
        await save.click()
        await expect(save).to_be_hidden()
        assert manager.config["common_rules"] == [updated]

        await panel.locator('nav a[href="/climate-manager/rooms"]').click()
        await panel.locator(".schedules-view .comparison-row").first.click()
        await panel.get_by_role("button", name="Ajouter une règle").click()
        await switch_rule_editor(drawer, "Modifier en YAML")
        await expect(content).to_contain_text("Nouvelle règle")
        await switch_rule_editor(drawer, "Modifier visuellement")
        await expect(name).to_have_value("Nouvelle règle")
        await switch_rule_editor(drawer, "Modifier en YAML")
        local = {
            "nom": "Lecture",
            "conditions": common["conditions"],
            "profil": "night",
            "min_duration": 7,
        }
        await replace(yaml.safe_dump(local, allow_unicode=True, sort_keys=False))
        assert manager.revision == 2
        await drawer.get_by_role("button", name="Enregistrer", exact=True).click()
        await expect(drawer).to_have_count(0)
        await expect(save).to_be_hidden()
        assert manager.config["rooms"][0]["rules"] == [*rooms[0]["rules"], local]
        assert manager.config["common_rules"] == [updated]
        assert not errors
        await browser.close()


@pytest.mark.asyncio
async def test_configuration_scope_and_delayed_notifications(
    climate_server, monkeypatch
):
    """Use real saves and the subscription while the panel is awaiting another reply."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:1]
    rule = dict(
        nom="Test",
        conditions=[dict(condition="state", entity_id="switch.plug_0", state="on")],
        targets={"room_0": "home"},
    )
    await manager.replace(0, {"rooms": rooms, "common_rules": [rule]})
    await hass.async_block_till_done()
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = await browser.new_page(
            viewport={"width": 1440, "height": 920}, service_workers="block"
        )
        page.set_default_timeout(10000)
        panel = await open_panel(page, hass, url, path="/config")
        dialog = panel.locator("ha-dialog")
        save = panel.get_by_role("button", name="Enregistrer", exact=True)
        await panel.evaluate("""p => {
            window.outdoor = value => p.main.querySelector("ha-form").dispatchEvent(
                new CustomEvent("value-changed", {detail:{value:{outdoor_temperature_sensor:value}}}));
            p.ruleEditor(null, 0);
            outdoor("sensor.exterieur");
        }""")
        assert await panel.evaluate("p => p.dirty && !p.detail.modified")
        await panel.evaluate("p => p.closeDetail()")
        await expect(save).to_be_visible()
        assert (
            await panel.evaluate("p => p.config.outdoor_temperature_sensor")
            == "sensor.exterieur"
        )
        await panel.evaluate("p => {p.ruleEditor(null, 0); outdoor('sensor.air')}")
        await (
            panel.locator(".drawer")
            .get_by_role("textbox", name="Nom de la règle")
            .fill("Partagée")
        )
        await (
            panel.locator(".drawer")
            .get_by_role("button", name="Fermer", exact=True)
            .click()
        )
        await expect(save).to_be_visible()
        assert manager.revision == 1
        await save.click()
        await expect(panel).to_have_js_property("revision", 2)
        assert not await panel.evaluate("p => p.conflict || p.dirty")
        assert manager.config["outdoor_temperature_sensor"] == "sensor.air"
        assert manager.config["common_rules"][0]["nom"] == "Partagée"
        await panel.evaluate("""p => {
            p.navigate(3);
            p.ruleEditor(null, 0);
        }""")
        await (
            panel.locator(".drawer")
            .get_by_role("textbox", name="Nom de la règle")
            .fill("Perdue")
        )
        await panel.get_by_role("button", name="Importer YAML").click()
        await expect(panel.locator(".drawer")).to_have_count(0)
        await expect(panel.get_by_text("avant l’import", exact=False)).to_be_visible()
        assert await panel.evaluate("p => p.config.common_rules[0].nom") == "Perdue"
        assert manager.config["common_rules"][0]["nom"] == "Partagée"
        await panel.evaluate("p => p.reload()")
        await dialog.get_by_role("button", name="Abandonner").click()
        await expect(dialog).to_have_count(0)
        await expect(save).to_be_hidden()
        # A fresh entry in the form while the file is being read must survive.
        await panel.evaluate("""p => p.importYaml({size:1, text:async () => {
            outdoor("sensor.late"); return "invalid";
        }})""")
        assert await panel.evaluate(
            "p => p.dirty && p.config.outdoor_temperature_sensor === 'sensor.late'"
        )
        await panel.evaluate("p => p.reload()")
        await dialog.get_by_role("button", name="Abandonner").click()
        await expect(dialog).to_have_count(0)
        await expect(save).to_be_hidden()
        await panel.evaluate("""p => {
            window.delayExport = async () => {
                let resume;
                const waiting = new Promise(resolve => resume = resolve);
                const receive = p.receive.bind(p);
                p.receive = (token, update) => {
                    const result = receive(token, update);
                    if (update.revision > p.revision) resume();
                    return result;
                };
                const call = p.call.bind(p);
                p.call = async (command, args) => {
                    const reply = await call(command,args);
                    if (command === "export") {
                        const config = structuredClone(p.saved);
                        config.rooms[0].name += " B";
                        await call("save",{revision:p.revision,config});
                        await waiting;
                    }
                    return reply;
                };
                try { await p.exportYaml(); }
                finally { p.call = call; p.receive = receive; }
            };
        }""")
        await panel.evaluate("() => delayExport()")
        await expect(panel).to_have_js_property("revision", 3)
        # Status may change without a new configuration revision. Simulate an
        # older notification arriving while a current response is in flight.
        assert await panel.evaluate("""async p => {
            const state = await p.call("get");
            const changed = structuredClone(state);
            changed.status.room_0.manual = !state.status.room_0.manual;
            await p.request(async token => {
                p.receive(token, changed);
                return state;
            });
            return p.status.room_0.manual === state.status.room_0.manual;
        }""")
        await panel.evaluate("() => { outdoor('sensor.local'); return delayExport(); }")
        await expect(panel.get_by_role("button", name="Recharger")).to_be_visible()
        assert (
            await panel.evaluate("p => p.config.outdoor_temperature_sensor")
            == "sensor.local"
        )
        assert manager.revision == 4
        # Simulate the missing notification of a stale save. No draft may be replaced.
        await panel.evaluate(
            "p => { p.conflict = false; p.notice.hidden = true; return p.commit(); }"
        )
        await expect(panel.get_by_role("button", name="Recharger")).to_be_visible()
        assert manager.revision == 4 and await panel.evaluate("p => p.dirty")
        assert await panel.evaluate("""async p => {
            const token = p.session;
            await p.request(async () => {
                const state = await p.call("get");
                p.session = {};
                return state;
            });
            const kept = p.dirty && p.revision === 3 && !p.busy;
            p.session = token;
            p.setBusy(token, false);
            return kept;
        }""")
        # A failed refresh of live readings cannot undo a confirmed save.
        await panel.evaluate("""async p => {
            await p.request(() => p.call("get"));
            outdoor("sensor.confirmed");
            const call = p.call.bind(p);
            p.call = async (command, args) => {
                if (command === "get") throw new Error("Offline");
                const reply = await call(command, args);
                if (command === "save") {
                    const status = structuredClone(reply.status);
                    status.room_0.manual = !status.room_0.manual;
                    p.receive(p.session, {revision:reply.revision, status});
                }
                return reply;
            };
            try { await p.commit(); }
            finally { p.call = call; }
        }""")
        assert manager.revision == 5
        assert manager.config["outdoor_temperature_sensor"] == "sensor.confirmed"
        assert await panel.evaluate(
            "p => p.revision === 5 && !p.dirty && !p.conflict && !p.busy"
        )
        await expect(
            panel.get_by_text("Impossible d’actualiser les relevés", exact=False)
        ).to_be_visible()
        await expect(save).to_be_hidden()
        # A switch on the page can close the editor of the same rule.
        # Both the new name and the switch state must be in the draft.
        await panel.locator(".common-rules .rule-list ha-list-item-button").click()
        await panel.get_by_role("textbox", name="Nom de la règle").fill("Renommée")
        await panel.locator(".rule-switch").evaluate("n => n.click()")
        await expect(panel.locator(".drawer")).to_have_count(0)
        await expect(
            panel.get_by_role("switch", name="Activer la règle · Renommée")
        ).not_to_be_checked()
        await expect(save).to_be_visible()
        assert manager.revision == 5
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 390), ("webkit", 320)])
async def test_variant_and_import_draft_safety(
    climate_server, monkeypatch, engine, width
):
    """Cover distinct temperatures, variant navigation and the narrow import footer."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:2]
    first, source = rooms
    first["profiles"]["idle"]["temperature"] = 18.5
    source["profiles"]["idle"]["temperature"] = 20
    first["plans"][0]["week"][0] = [dict(start=0, end=60, target=18.5)]
    source["plans"][0]["week"][0] = [
        dict(start=0, end=60, target=23),
        dict(start=60, end=120, target="idle"),
    ]
    internal = dict(
        condition="state",
        entity_id="schedule.internal",
        attribute="target",
        state="idle",
        alias="Semaine",
    )
    first["plans"].append(
        dict(name="Présence", conditions=[internal], week=[[] for _ in range(7)])
    )
    first["rules"] = [dict(nom="Test", temperature=18, conditions=[dict(internal)])]
    await manager.replace(0, {"rooms": rooms, "common_rules": []})
    await hass.async_block_till_done()
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            has_touch=True,
            is_mobile=True,
            service_workers="block",
            color_scheme="dark" if width == 320 else "light",
            locale="fr-FR",
        )
        page.set_default_timeout(12000)
        panel = await open_panel(page, hass, url, path="/schedules")
        dialog = panel.locator("ha-dialog")

        async def answer(name):
            await dialog.get_by_role("button", name=name, exact=True).click()
            await expect(dialog).to_have_count(0)

        await panel.evaluate("""p => {
            window.week = () => {
                const [r, source] = p.config.rooms;
                p.copyWeek(r, r.plans[0], [source]);
            };
            window.variant = () => {
                const r = p.config.rooms[0];
                p.variant(r, r.plans[1]);
            };
            p.navigate(1, 0, {plan:0});
            week();
        }""")
        drawer = panel.locator(".drawer")
        await expect(dialog).to_have_count(0)
        await expect(drawer).to_contain_text("températures fixes de la semaine source")
        await drawer.get_by_role("button", name="Fermer", exact=True).click()
        assert not await panel.evaluate("p => p.dirty")
        await panel.evaluate("""p => {
            p.config.rooms[1].profiles.idle.name = "Absent ici";
            week();
        }""")

        async def choose_source():
            await drawer.locator("ha-selector").evaluate("""n => n.dispatchEvent(
                new CustomEvent("value-changed", {detail:{value:"room_1"}}))""")

        await choose_source()
        await expect(drawer.locator(".copy-week li")).to_have_text(["Absent ici"])
        await drawer.get_by_role("button", name="Fermer", exact=True).click()
        assert not await panel.evaluate("p => p.dirty")
        await panel.evaluate("""p => {
            p.config.rooms[1].profiles.idle.name = "Éco";
            week();
        }""")
        await choose_source()
        await drawer.get_by_role("button", name="Fermer", exact=True).click()
        assert await panel.evaluate(
            "p => p.config.rooms[0].plans[0].week[0].map(s=>s.target)"
        ) == [23, "idle"]
        assert (
            await panel.evaluate("p => p.config.rooms[0].profiles.idle.temperature")
            == 18.5
        )
        assert first["plans"][0]["week"][0][0]["target"] == 18.5
        await panel.evaluate("() => variant()")
        await expect(panel.locator(".schedule-conditions")).to_have_text(
            "Planning de la pièce · profil Éco"
        )
        await panel.get_by_role("button", name="Toutes les pièces", exact=True).click()
        await expect(panel.locator(".schedules-view")).to_be_visible()
        await panel.get_by_role("button", name="Reprendre", exact=True).click()
        await expect(panel.locator(".schedule")).to_be_visible()
        await panel.evaluate("() => variant()")
        name = panel.get_by_role("textbox", name="Nom de la variante")
        await name.fill("")
        await panel.get_by_role("button", name="Toutes les pièces", exact=True).click()
        await expect(page).to_have_url(url + "/climate-manager/rooms/room_0")
        await expect(name).to_have_value("")
        await panel.locator(".profile").first.click()
        await expect(name).to_have_value("")
        await drawer.get_by_role("button", name="Abandonner la saisie").click()
        assert (
            await panel.evaluate("p => p.config.rooms[0].plans[1].name") == "Présence"
        )
        await panel.evaluate("() => variant()")
        await name.fill("Brouillon temporaire")
        await page.go_back()
        await expect(drawer).to_have_count(0)
        assert (
            await panel.evaluate("p => p.config.rooms[0].plans[1].name")
            == "Brouillon temporaire"
        )
        assert manager.revision == 1
        await panel.evaluate("""p => {
            p.navigate(1,0);
            p.edit(() => p.config.rooms[0].profiles.idle.name="Réduit");
            p.ruleEditor(p.config.rooms[0],0);
        }""")
        await expect(panel.locator(".schedule-conditions")).to_contain_text(
            "profil Réduit"
        )
        await panel.evaluate("p => p.closeDetail()")
        await panel.evaluate("p => p.navigate(1)")
        await expect(
            panel.get_by_text("Brouillon · semaine standard", exact=False)
        ).to_be_visible()
        await expect(panel.locator(".save-reminder")).to_have_count(0)
        assert manager.revision == 1
        await panel.evaluate("p => p.reload()")
        await answer("Abandonner")
        await expect(panel).to_have_js_property("dirty", False)
        await panel.evaluate("""async p => {
            p.navigate(3);
            const {yaml} = await p.call("export");
            await p.importYaml(new File([yaml],"configuration.yaml"));
        }""")
        await expect(dialog).to_have_js_property("headerTitle", "Importer le YAML ?")
        await expect(
            dialog.get_by_role("button", name="Charger le brouillon")
        ).to_be_in_viewport(ratio=1)
        await expect(dialog.get_by_role("button", name="Annuler")).to_be_in_viewport(
            ratio=1
        )
        assert await dialog.locator("ha-dialog-footer ha-button").evaluate_all(r"""buttons => buttons.length === 2 && buttons.every(b => {
            const text = [...b.childNodes].find(n => n.nodeType===Node.TEXT_NODE);
            const range = document.createRange();
            return [...text.data.matchAll(/\S+/g)].every(word => {
                range.setStart(text,word.index);
                range.setEnd(text,word.index + word[0].length);
                return range.getClientRects().length === 1;
            });
        })""")
        await panel.evaluate("""p => p.main.querySelector("ha-form").dispatchEvent(
            new CustomEvent("value-changed",{detail:{value:{outdoor_temperature_sensor:"sensor.recent"}}}))""")
        await answer("Charger le brouillon")
        assert (
            await panel.evaluate("p => p.config.outdoor_temperature_sensor")
            == "sensor.recent"
        )
        assert manager.revision == 1
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 320)])
async def test_manual_service_error_keeps_reported_mode_and_target(
    climate_server, monkeypatch, tmp_path, engine, width
):
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    room = dict(setup_rooms(hass)[0], rules=[], manual_duration="indefinite")
    climate = room["climate"]
    attrs = dict(hass.states.get(climate).attributes, target_temp_step=0.5)
    hass.states.async_set(climate, "heat", attrs)
    await manager.replace(0, {"rooms": [room], "common_rules": []})

    async def fail(call):
        raise ValueError("Échec du thermostat")

    hass.services.async_register("climate", "set_temperature", fail)
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 740},
            is_mobile=width < 600,
            has_touch=width < 600,
            service_workers="block",
        )
        page.set_default_timeout(10000)
        panel = await open_panel(page, hass, url)
        card = panel.locator("ha-card.compact")
        detail = panel.locator(".room-detail")
        message = detail.locator(".adjustment-error")
        await panel.evaluate("p => p.adjust(p.config.rooms[0],18,5)")
        await expect(card.locator(".reason")).to_have_text("Échec de commande")
        await open_room(panel, card)
        await expect(message).to_contain_text("réservé à la reprise")
        await expect(message).to_contain_text("Mode Auto")
        await detail.get_by_role(
            "button", name="Augmenter la consigne · Bureau 0"
        ).click()
        await expect(message).to_contain_text("Échec de l’appel au thermostat")
        await expect(message).to_contain_text("Mode Manuel · Consigne relevée 18 °C")
        await expect(
            detail.get_by_role("button", name="Analyse", exact=True)
        ).to_be_in_viewport(ratio=0.95)
        assert await detail.locator(".room-body").evaluate(
            "d => d.scrollWidth <= d.clientWidth"
        )
        await page.screenshot(path=tmp_path / "manual-error.png")
        hass.states.async_set(climate, "heat", dict(attrs, temperature=18.5))
        await expect(message).to_contain_text("Mode Manuel · Consigne relevée 18,5 °C")
        await expect(card.locator(".setpoint strong")).to_have_text("18,5 °C")
        setup_rooms(hass)
        await detail.locator("ha-switch").click()
        await expect(card.locator(".mode")).to_be_checked()
        await expect(message).to_have_count(0)
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 390)])
async def test_vacation_editor(climate_server, monkeypatch, engine, width, tmp_path):
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:2]
    for r in rooms:
        r["rules"] = []
        r["profiles"]["idle"]["name"] = "Vacances"
    entity = "input_datetime.retour"
    due = datetime.fromtimestamp(time.time() + 86400, ZoneInfo("Europe/Paris"))
    hass.states.async_set(
        entity,
        due.strftime("%Y-%m-%d %H:%M:%S"),
        {
            "friendly_name": "Retour maison",
            "has_date": True,
            "has_time": True,
            "timestamp": due.timestamp(),
        },
    )
    await manager.replace(0, {"rooms": rooms, "common_rules": []})
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            has_touch=width < 600,
            is_mobile=width < 600,
            locale="fr-FR",
            service_workers="block",
        )
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        panel = await open_panel(page, hass, url, path="/config")
        drawer = panel.locator(".drawer")
        open_settings = panel.get_by_role("button", name="Configurer le mode vacances")
        save = panel.get_by_role("button", name="Enregistrer", exact=True)
        close = drawer.get_by_role("button", name="Fermer", exact=True)
        palm = panel.locator(".vacation .room-symbol")
        for scheme, accent in [
            ("dark", "rgb(255, 159, 60)"),
            ("light", "rgb(183, 73, 0)"),
        ]:
            await page.emulate_media(color_scheme=scheme)
            await expect(panel.locator("nav ha-tab[active]")).to_have_css(
                "color", accent
            )
            await expect(palm).to_have_css("color", accent)
        await expect(panel.get_by_role("button", name="Exporter YAML")).to_have_css(
            "background-color", "rgb(183, 73, 0)"
        )
        await open_settings.click()
        await expect(
            drawer.get_by_role("button", name="Ajouter une condition")
        ).to_be_visible()
        await select_entity(
            drawer.locator("ha-entity-picker"), "Retour maison", mobile=width < 600
        )
        profile, advance = (
            drawer.locator("ha-select").first,
            drawer.locator("ha-select").last,
        )
        await profile.click()
        await profile.get_by_text("Vacances", exact=True).last.click()
        exceptions = drawer.locator(".exceptions")
        await exceptions.get_by_role("button", name="Ajouter une exception").click()
        await exceptions.locator("ha-dropdown-item").filter(has_text="Bureau 1").click()
        dialog = panel.locator("ha-dialog")
        await dialog.get_by_text("Ne pas appliquer", exact=True).click()
        await dialog.get_by_role("button", name="Choisir").click()
        await expect(exceptions).to_contain_text("Ne pas appliquer")
        await advance.click()
        await advance.get_by_text("Fixe", exact=True).last.click()
        await drawer.get_by_role("spinbutton", name="Avance (min)").fill("90")
        await fits(panel)
        await page.screenshot(path=tmp_path / "vacation.png")
        await close.click()
        await expect(save).to_be_visible()
        assert "vacation" not in manager.config
        await save.click()
        await expect(save).to_be_hidden()
        assert manager.config["vacation"] == {
            "return_entity": entity,
            "advance": 90,
            "conditions": [],
            "targets": {"room_0": "idle"},
            "profile_group": {"profile": "Vacances", "rooms": ["room_0"]},
        }
        assert manager.ctrl.status["room_0"]["source"] == "vacation"
        assert manager.ctrl.status["room_1"]["source"] == "schedule"
        await panel.locator('nav a[href="/climate-manager/config"]').click()
        await open_settings.click()
        await expect(
            drawer.get_by_role("spinbutton", name="Avance (min)")
        ).to_have_value("90")
        if width < 600:
            await wait_for_sheet(panel)
        await advance.click()
        await advance.get_by_text("Automatique", exact=True).last.click()
        await expect(
            drawer.get_by_text("Chaque pièce anticipe", exact=False)
        ).to_be_visible()
        await drawer.get_by_role("button", name="Enregistrer", exact=True).click()
        await expect(drawer).to_have_count(0)
        await expect(save).to_be_hidden()
        assert manager.config["vacation"]["advance"] == "auto"
        await panel.locator('nav a[href="/climate-manager/config"]').click()
        await open_settings.click()
        await delete_from_drawer(drawer)
        await save.click()
        await expect(save).to_be_hidden()
        assert "vacation" not in manager.config
        assert not errors
        await browser.close()
