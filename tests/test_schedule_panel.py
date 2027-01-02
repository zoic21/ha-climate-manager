"""Edit a shared boundary and copy a week through the actual HA panel."""

import os
from unittest.mock import AsyncMock

import pytest
from benchmark_conditions import setup_rooms
from homeassistant.components.websocket_api import commands
from playwright.async_api import async_playwright, expect
from test_panel import (
    delete_from_drawer,
    fits,
    increase_setpoint,
    open_panel,
    wait_for_sheet,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 390)])
async def test_schedule_draft(climate_server, monkeypatch, engine, width):
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:3]
    for room in rooms:
        room["rules"] = []
    destination, incomplete, compatible = rooms
    for key in ("night", "away"):
        del destination["profiles"][key]
    destination["plans"][0]["week"] = [
        [{"start": 420, "end": 540, "target": "home"}] for _ in range(7)
    ]
    incomplete["plans"][0]["week"][0][0]["target"] = "night"
    incomplete["plans"][0]["week"][3][0]["target"] = "night"
    incomplete["plans"][0]["week"][6][0]["target"] = "away"
    compatible["profiles"]["local"] = {"name": "éco", "temperature": 19, "tolerance": 0}
    del compatible["profiles"]["idle"]
    compatible["plans"][0]["week"] = [
        [
            {"start": 0, "end": 540, "target": "local"},
            {"start": 660, "end": 1440, "target": 19},
        ]
        for _ in range(7)
    ]
    await manager.replace(0, {**manager.config, "rooms": rooms})
    await hass.async_block_till_done()
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        mobile = width < 600
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            is_mobile=mobile,
            has_touch=mobile,
            color_scheme="dark" if mobile else "light",
            service_workers="block",
        )
        page.set_default_timeout(12000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        panel = await open_panel(page, hass, url, path="/schedules/room_0")
        drawer = panel.locator(".drawer")
        close = drawer.get_by_role("button", name="Fermer", exact=True)
        summary = drawer.locator(".changes > div")
        link = drawer.locator("ha-switch")
        save = panel.get_by_role("button", name="Enregistrer", exact=True)

        async def choose(form, option):
            select = form.locator("ha-select")
            await select.click()
            await select.get_by_text(option, exact=True).last.click()

        await expect(page).to_have_url(url + "/climate-manager/rooms/room_0")
        if mobile:
            await panel.get_by_role("button", name="Voir les 7 jours").click()

        async def open_slot(interval):
            await panel.locator(".week ha-button.selected").click()
            if mobile:
                await wait_for_sheet(panel)
            await panel.get_by_role("button", name=interval).first.click()

        await open_slot("07:00 – 09:00")
        await expect(link).to_have_count(0)
        await drawer.get_by_role("button", name="Diviser").click()
        await expect(summary).to_have_text(
            ["07:00 – 08:00 · Confort · 21 °C", "08:00 – 09:00 · Confort · 21 °C"]
        )
        await choose(drawer, "Éco · 18 °C")
        await expect(summary.last).to_have_text("08:00 – 09:00 · Éco · 18 °C")
        await fits(panel)
        await close.click()
        await open_slot("07:00 – 08:00")
        await expect(link).to_have_count(1)
        await link.click()
        end = drawer.get_by_role("textbox", name="Fin")
        await end.fill("09:00")
        await close.click()
        await expect(drawer.locator("ha-alert")).to_contain_text("créneau suivant")
        await end.fill("08:20")
        await expect(summary).to_have_text(
            ["07:00 – 08:20 · Confort · 21 °C", "08:20 – 09:00 · Éco · 18 °C"]
        )
        await fits(panel)
        await close.click()
        await open_slot("08:20 – 09:00")
        await link.click()
        await drawer.get_by_role("textbox", name="Début").fill("07:50")
        await expect(summary.first).to_have_text("07:00 – 07:50 · Confort · 21 °C")
        await drawer.get_by_role("textbox", name="Début").fill("08:20")
        await close.click()
        await open_slot("08:20 – 09:00")
        await drawer.get_by_role("button", name="Diviser").click()
        await choose(drawer, "Température fixe")
        await drawer.get_by_role("spinbutton", name="Fixe").fill("19")
        await expect(summary.last).to_have_text("08:40 – 09:00 · Fixe · 19 °C")
        await close.click()
        # A slot moved into a gap may extend its linked neighbour across a
        # third slot. Reject both directions before changing the local draft.
        for side, start, end, conflict in (
            (0, "10:00", "11:00", "08:40 – 09:00"),
            (1, "05:00", "06:00", "07:00 – 08:20"),
        ):
            await open_slot("08:20 – 08:40")
            await link.nth(side).click()
            # Ensure the neighbour is linked before moving into a free interval.
            await expect(summary).to_have_count(2)
            await drawer.get_by_role("textbox", name="Début").fill(start)
            await drawer.get_by_role("textbox", name="Fin").fill(end)
            await close.click()
            await expect(drawer.locator("ha-alert")).to_contain_text(conflict)
            await drawer.get_by_role("button", name="Abandonner la saisie").click()
        assert manager.revision == 1
        await save.click()
        await expect(save).to_be_hidden()
        day = await panel.evaluate("el => el.today().day")
        assert manager.config["rooms"][0]["plans"][0]["week"][day] == [
            {"start": 420, "end": 500, "target": "home"},
            {"start": 500, "end": 520, "target": "idle"},
            {"start": 520, "end": 540, "target": 19},
        ]
        await page.goto(
            url + "/climate-manager/schedules/room_0", wait_until="domcontentloaded"
        )
        await panel.get_by_role("button", name="Options du planning").click()
        await (
            panel.locator("ha-dropdown-item")
            .filter(has_text="Reprendre une semaine")
            .click()
        )
        await expect(panel.locator("ha-dialog")).to_have_count(0)
        await choose(drawer, "Bureau 1")
        await expect(drawer.locator("ha-alert li")).to_have_text(["Nuit", "Absent"])
        await expect(save).to_be_disabled()
        await choose(drawer, "Bureau 2")
        await expect(drawer.locator(".copy-week ha-alert")).to_be_hidden()
        assert manager.revision == 2
        await drawer.get_by_role("button", name="Enregistrer", exact=True).click()
        await expect(drawer).to_have_count(0)
        await expect(save).to_be_hidden()
        result = manager.config["rooms"][0]
        assert result["profiles"] == destination["profiles"]
        assert (
            result["plans"][0]["week"]
            == [
                [
                    {"start": 0, "end": 540, "target": "idle"},
                    {"start": 660, "end": 1440, "target": 19},
                ]
            ]
            * 7
        )
        assert manager.config["rooms"][2]["plans"] == compatible["plans"]
        assert not errors
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("engine", "width"), [("chromium", 1280), ("webkit", 390), ("webkit", 820)]
)
async def test_room_week(climate_server, monkeypatch, tmp_path, engine, width):
    """Edit a group and a profile together, then change just one day."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    room = setup_rooms(hass)[0]
    room["name"] = (
        "Chambre principale"
        if width != 820
        else "Chambre supplémentaire à l’étage côté jardin"
    )
    room["profiles"]["night"]["temperature"] = 18
    room["profiles"]["vacation"] = {
        "name": "Vacances",
        "temperature": 15,
        "tolerance": 0,
    }
    week = room["plans"][0]["week"]
    week[5][0]["target"] = "night"
    week[6][0]["target"] = 18
    conditions = [{"condition": "state", "entity_id": "switch.plug_0", "state": "on"}]
    room["rules"] = [
        {"nom": "Prise de la chambre", "conditions": conditions, "profil": "home"}
    ]
    common = {
        "nom": "Absence",
        "conditions": conditions,
        "targets": {room["id"]: "idle"},
    }
    await manager.replace(0, {"rooms": [room], "common_rules": [common]})
    await hass.async_block_till_done()
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 900},
            is_mobile=width < 600,
            has_touch=width <= 820,
            service_workers="block",
        )
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        panel = await open_panel(page, hass, url, path="/rooms")
        await expect(panel.locator(".schedules-view")).to_be_visible()
        await expect(panel.locator(".modes .active")).to_have_text("Plannings")
        await expect(
            panel.get_by_role("button", name="Ajouter une pièce")
        ).to_have_count(1)
        await fits(panel, editing=False)
        await page.screenshot(path=tmp_path / "plannings.png")
        await panel.locator(".comparison-row").first.click()
        drawer = panel.locator(".drawer")
        rows = panel.locator(".week ha-button")
        close = drawer.get_by_role("button", name="Fermer", exact=True)
        save = panel.get_by_role("button", name="Enregistrer", exact=True)
        await expect(panel.locator("nav a")).to_have_count(4)
        await expect(panel.locator(".profile")).to_have_count(5)
        await expect(rows).to_have_count(3 if width <= 820 else 7)
        await expect(panel.get_by_text("Gérer les profils")).to_have_count(0)
        await expect(panel.locator(".week .selected .day-label")).to_be_visible()
        await expect(panel.locator(".week .day-label ha-icon")).to_have_count(0)
        await expect(
            panel.locator("ha-dropdown-item").filter(has_text="Ajouter une variante")
        ).to_have_count(1)
        rules = panel.locator(".room-rules")
        await expect(
            rules.get_by_role("button", name="Prise de la chambre")
        ).to_be_visible()
        await expect(
            rules.get_by_role("button", name="Règles communes")
        ).to_be_visible()
        await expect(rules.locator(".priority")).to_have_count(0)
        await fits(panel, editing=False)
        await page.screenshot(path=tmp_path / "piece.png")
        if width > 820:
            await panel.get_by_role("button", name="Regrouper les jours").click()
        await expect(rows).to_have_count(3)
        await rows.first.click()
        await expect(drawer).to_contain_text("5 jours")
        await expect(panel.locator("ha-dialog")).to_have_count(0)
        await drawer.get_by_role("button", name="Diviser").click()
        await expect(drawer.locator(".changes > div")).to_have_count(2)
        await fits(panel)
        await page.screenshot(path=tmp_path / "groupe.png")
        await close.click()
        await expect(rows.first.locator(".track b")).to_have_count(2)
        await panel.locator(".profile").nth(1).click()
        await expect(
            drawer.get_by_text("Créneaux du planning", exact=False)
        ).to_have_count(0)
        await expect(
            drawer.get_by_text("Règle commune · Absence", exact=False)
        ).to_have_count(0)
        await increase_setpoint(drawer).click()
        await close.click()
        await expect(rows.first.locator(".track b")).to_have_text(["Éco · 18,5°"] * 2)
        await panel.get_by_role("button", name="Voir les 7 jours").click()
        await expect(rows).to_have_count(7)
        await rows.nth(1).click()
        await drawer.get_by_role("button", name="12:00 – 24:00").click()
        await delete_from_drawer(drawer)
        await expect(save).to_be_visible()
        assert manager.revision == 1
        await save.click()
        await expect(save).to_be_hidden()
        actual = manager.config["rooms"][0]
        assert actual["profiles"]["idle"]["temperature"] == 18.5
        assert actual["profiles"]["idle"]["tolerance"] == 0
        result = actual["plans"][0]["week"]
        assert [len(d) for d in result] == [2, 1, 2, 2, 2, 1, 1]
        assert result[5:] == week[5:]
        await expect(panel.locator(".room-settings")).to_be_visible()
        assert not errors
        await browser.close()
