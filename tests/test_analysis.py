"""Drive yesterday's recorded decisions through the actual HA history stream."""

import json
import os
import re
from datetime import timedelta
from time import perf_counter
from unittest.mock import AsyncMock
from urllib.parse import urljoin

import pytest
from benchmark_conditions import setup_rooms
from homeassistant.components.recorder import get_instance
from homeassistant.components.websocket_api import commands
from homeassistant.util import dt as dt_util
from playwright.async_api import async_playwright, expect
from test_learning import rise
from test_panel import fits, open_panel, open_room


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("engine", "width", "role"),
    [("chromium", 1280, "system-admin"), ("webkit", 375, "system-users")],
)
async def test_reported_day(climate_server, monkeypatch, tmp_path, engine, width, role):
    """Keep actual valve reports separate from editable slots and permission-filtered data."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)
    room = dict(rooms[0], name="Chambre principale", rules=[])
    living = dict(rooms[1], name="Séjour", rules=[])
    living["contacts"] = [f"binary_sensor.window_{i}" for i in range(4)]
    for i, entity in enumerate(living["contacts"]):
        hass.states.async_set(entity, "off", {"friendly_name": f"Baie vitrée {i}"})
    living["profiles"]["home"]["temperature"] = 20.5
    hass.states.async_set(
        living["climate"],
        "heat",
        dict(
            hass.states.get(living["climate"]).attributes,
            temperature=20.5,
            current_temperature=20.5,
            current_humidity=57,
            hvac_action="heating",
        ),
    )
    living["plans"][0]["week"] = [
        [{"start": 0, "end": 1440, "target": "home"}] for _ in range(7)
    ]
    room["profiles"]["idle"].update(name="Lecture", icon="mdi:book", color="#8c44ce")
    room["plans"][0]["week"] = [
        [
            {"start": 0, "end": 1080, "target": "idle"},
            {"start": 1080, "end": 1440, "target": "home"},
        ]
        for _ in range(7)
    ]
    await manager.replace(0, {"rooms": [room, living], "common_rules": []})
    await hass.async_block_till_done()
    sensors = manager.snapshot()["analysis"]
    start = dt_util.start_of_local_day() - timedelta(days=1)

    def record(hour, source, actual, *, item=room, minute=0, **attrs):
        hass.states.async_set(
            sensors[item["id"]]["sensor"],
            source,
            dict(room_id=item["id"], actual=actual, **attrs),
            timestamp=(start + timedelta(hours=hour, minutes=minute)).timestamp(),
        )

    record(1, "schedule", 17, target=17, profile_name="Nuit")
    record(3, "manual", 20, manual=True)
    record(4, "manual", 20, manual=True, pending=False)
    record(5, "unavailable", None)
    record(7, "schedule", 18, target=19, profile_name="Lecture")
    record(
        8,
        "schedule",
        18,
        minute=48,
        target=18,
        profile_name="Lecture",
        profile_style={"color": "#8c44ce", "icon": "mdi:book"},
    )
    record(0, "common", 20, item=living, profile_name="Nuit", target=20, rule="Nuit")
    record(
        8, "schedule", 20.5, item=living, minute=48, target=20.5, profile_name="Confort"
    )
    await hass.async_block_till_done()
    await get_instance(hass).async_block_till_done()
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 812},
            has_touch=width < 600,
            is_mobile=width < 600,
            timezone_id="America/Los_Angeles",
            service_workers="block",
        )
        page.set_default_timeout(10000)
        await page.clock.set_fixed_time(start + timedelta(hours=8))
        panel = await open_panel(page, hass, url, group=role)
        cards = panel.locator("ha-card.compact")
        detail = await open_room(panel, cards.first)
        recorded = detail.locator(".recorded")
        await expect(recorded).to_have_count(5)
        await expect(recorded.nth(2)).to_have_accessible_name(
            re.compile("03:00 – 05:00 · Manuel · 20 °C")
        )
        await expect(recorded.nth(3)).to_have_accessible_name(
            re.compile("05:00 – 07:00 · Sans historique")
        )
        await expect(recorded.nth(4)).to_have_accessible_name(
            re.compile("Écart de consigne · 18 °C")
        )
        current = detail.locator(".day-bands .current")
        # A mismatch must stay visible even when the name and reading match.
        await expect(current).to_have_count(0)
        await expect(detail.locator(".planned").first).to_have_accessible_name(
            re.compile("08:00 – 18:00 · Lecture · 18 °C")
        )
        await page.clock.set_fixed_time(start + timedelta(hours=13, minutes=32))
        await panel.evaluate("p => p.render()")
        await expect(current).to_have_accessible_name(
            re.compile("En cours · 08:48 – 18:00 · Lecture · 18 °C")
        )
        await expect(detail.locator(".room-day time")).to_have_text("13:32")
        await expect(current.locator("ha-icon")).to_have_js_property("icon", "mdi:book")
        planned = detail.locator(".planned")
        await expect(planned).to_have_count(1)
        info = detail.locator(".transition")
        await current.click()
        await expect(info).to_contain_text("08:48 – 18:00")
        await expect(info).to_contain_text("En cours")
        await page.screenshot(path=tmp_path / "continuous.png")
        await recorded.nth(2).click()
        await expect(info).to_contain_text("Consigne relevée")
        await expect(info).to_contain_text("20 °C")
        await page.screenshot(path=tmp_path / "hybrid.png")
        await recorded.nth(3).click()
        await expect(info).to_contain_text("Sans historique")
        await expect(info).not_to_contain_text("°C")
        await planned.last.click()
        await expect(info).to_contain_text("Consigne prévue")
        await expect(info).to_contain_text("21 °C")
        assert await detail.locator(".room-body").evaluate(
            "n=>n.scrollWidth<=n.clientWidth"
        )
        await page.keyboard.press("Escape")
        await expect(detail).to_have_count(0)
        assert await panel.evaluate("p=>p.dayView===null")
        # A rule changed the actual profile even though the plan is constant.
        await open_room(panel, cards.last)
        await expect(detail.locator(".source")).to_contain_text(
            "Aucun changement prévu"
        )
        await expect(recorded).to_have_accessible_name(
            re.compile("00:00 – 08:48 · Nuit")
        )
        await expect(current).to_have_accessible_name(
            re.compile("08:48 – 24:00 · Confort · 20,5 °C")
        )
        await recorded.click()
        await expect(info).to_contain_text("20 °C")
        await expect(info).to_contain_text("Consigne relevée")
        await page.screenshot(path=tmp_path / "living.png")
        openings = detail.get_by_role("button", name=re.compile("Ouvrants"))
        await expect(openings).to_have_text("4 fermés")
        await openings.click()
        await expect(detail.locator(".contact-list .row")).to_have_count(4)
        await expect(detail.locator(".contact-list")).to_contain_text("Baie vitrée 3")
        await openings.click()
        await expect(detail.locator(".contact-list")).to_be_hidden()
        if width < 600:
            # Keep the room, selection and permissions when rotating a tablet.
            await page.set_viewport_size({"width": 1180, "height": 820})
            await expect(panel.locator("ha-card.drawer.room-detail")).to_be_visible()
            await expect(info).to_contain_text("00:00 – 08:48")
            await expect(openings).to_have_text("4 fermés")
            await expect(
                detail.locator(".room-tools ha-icon-button").get_by_role("button")
            ).to_have_accessible_name("Analyse")
            await page.screenshot(path=tmp_path / "tablet.png")
            await page.set_viewport_size({"width": 820, "height": 1180})
            await expect(detail.get_by_role("dialog")).to_be_visible()
            await expect(info).to_contain_text("00:00 – 08:48")
            await current.click()
            await expect(info).to_contain_text("08:48 – 24:00")
            await page.screenshot(path=tmp_path / "portrait.png")
        else:
            await open_room(panel, cards.first)
            await expect(current).to_have_accessible_name(re.compile("Lecture · 18 °C"))
            await expect(info).not_to_contain_text("00:00 – 08:48")
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 390)])
async def test_history(climate_server, monkeypatch, tmp_path, engine, width):
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    rooms = setup_rooms(hass)
    humidity = {
        "device_class": "humidity",
        "unit_of_measurement": "%",
        "friendly_name": "Humidité",
    }
    hass.states.async_set("sensor.humidity_0", "66", humidity)
    await manager.replace(0, {**manager.config, "rooms": rooms})
    await hass.async_block_till_done()
    sensor = manager.snapshot()["analysis"]["room_0"]["sensor"]
    applied = hass.states.get(sensor).attributes
    hass.states.async_set("sensor.humidity_0", "50", humidity)
    await hass.async_block_till_done()
    idle = hass.states.get(sensor).attributes
    assert applied["analysis"]["rules"] == [0, -1]
    assert idle["analysis"]["rules"] == [0, 0]
    # Use two real snapshots. Today the threshold is different.
    start = dt_util.start_of_local_day() - timedelta(days=1)

    def record(entity, value, attrs, minute):
        stamp = (start + timedelta(minutes=minute)).timestamp()
        hass.states.async_set(entity, value, attrs, timestamp=stamp)

    # A restart briefly loses the reported setpoint, then receives the same
    # value again. A real adjustment and a prolonged outage must remain distinct.
    manual = dict(idle, manual=True, target=None, actual=20.5, pending=False)
    missing = dict(
        manual, actual=None, error="Thermostat ou consigne indisponible", fault=True
    )
    record(sensor, "manual", manual, 310)
    record(sensor, "manual", missing, 311)
    record(sensor, "manual", manual, 312)
    record(
        sensor,
        "manual",
        dict(manual, error="En attente de stabilisation", fault=False),
        313,
    )
    record(sensor, "manual", manual, 314)
    record(sensor, "manual", dict(manual, actual=21), 315)
    record(sensor, "manual", missing, 320)
    record(sensor, "manual", manual, 325)
    record("input_number.limit", "60", {}, 355)
    record("sensor.humidity_0", "48", humidity, 357)
    record(sensor, "schedule", idle, 360)
    opening = dict(
        idle,
        error="Vérification des fenêtres",
        contact="Ouverture · Baie du séjour",
        command=None,
    )
    record(sensor, "schedule", opening, 400)
    record(sensor, "schedule", idle, 401)
    record("sensor.humidity_0", "66", humidity, 559)
    record(sensor, "rule", dict(applied, pending=True), 560)
    record(sensor, "rule", dict(applied, pending=False, actual=19), 560.5)
    record("sensor.humidity_0", "50", humidity, 639)
    record(sensor, "schedule", dict(idle, pending=True, actual=19), 640)
    record(sensor, "schedule", dict(idle, pending=False, actual=18), 641)
    attrs = hass.states.get("climate.room_0").attributes
    for m in range(5, 1440, 5):
        # Two cycles straddling a manual adjustment, gaps and an automatic rule.
        action = "idle"
        if 305 <= m < 330:
            action = "preheating"
        elif 550 <= m < 585:
            action = "heating"
        record(
            "climate.room_0",
            "heat",
            {
                **attrs,
                "current_temperature": 18 + (m % 120) / 120,
                "hvac_action": action,
            },
            m,
        )
    # Both sides of this two-hour recording are unknown. Only one hour is heating.
    record("climate.room_1", "heat", {"hvac_action": "heating"}, 600)
    record("climate.room_1", "heat", {"hvac_action": "idle"}, 660)
    record("climate.room_1", "unavailable", {}, 720)
    record("climate.room_3", "heat", {"hvac_action": "heating"}, 600)
    record("climate.room_3", "unavailable", {}, 600.25)
    record("climate.room_4", "heat", {"hvac_action": "idle"}, 600)
    record("climate.room_4", "unavailable", {}, 601)
    # Ends as the other two start. The peak must never include all three.
    record("climate.room_5", "heat", {"hvac_action": "heating"}, 599.75)
    record("climate.room_5", "unavailable", {}, 600)
    await hass.async_block_till_done()
    await get_instance(hass).async_block_till_done()

    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 920},
            device_scale_factor=1.5 if width >= 600 else 2,
            locale="fr-FR",
            timezone_id="America/Los_Angeles",
            has_touch=width < 600,
            is_mobile=width < 600,
            service_workers="block",
        )
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        frames = []
        page.on(
            "websocket",
            lambda ws: ws.on("framesent", lambda msg: frames.append(json.loads(msg))),
        )
        page.set_default_timeout(10000)
        # Simulate the unversioned panel remaining in an open tab after an upgrade.
        await page.add_init_script(
            "customElements.define('climate-manager-panel', class extends HTMLElement {});"
        )
        scripts = set()
        page.on("request", lambda req: scripts.add(req.url))
        panel = await open_panel(page, hass, url)
        module = await panel.evaluate("el => el.panel.config._panel_custom.module_url")
        assert url + module in scripts
        assert urljoin(url + module, "drawer.js") in scripts
        assert urljoin(url + module, "analysis.js") not in scripts

        def streams():
            return [
                msg
                for msg in frames
                if isinstance(msg, dict) and msg.get("type") == "history/stream"
            ]

        nav = panel.locator("hass-tabs-subpage nav")
        assert await nav.evaluate("el => el.classList.contains('bottom-bar')") == (
            width < 600
        )
        await nav.locator('a[href="/climate-manager/rooms"]').click()
        await expect(panel.locator(".schedules-view")).to_be_visible()
        await panel.locator(".modes").get_by_role("button", name="Profils").click()
        profiles = panel.locator(".profiles-view .profile-room")
        await expect(profiles).to_have_count(len(rooms))
        await expect(profiles.nth(1)).to_contain_text("21°")
        await fits(panel, editing=False)
        await profiles.nth(1).locator(".room-name").click()
        await expect(panel.locator(".sheet-picker ha-button")).to_have_text("Bureau 1")
        await panel.get_by_role("button", name="Toutes les pièces", exact=True).click()
        await expect(profiles).to_have_count(len(rooms))
        await panel.locator(".modes").get_by_role("button", name="Plannings").click()
        await panel.get_by_role("button", name="Lundi", exact=True).click()
        schedules = panel.locator(".schedules-view .comparison-row")
        await expect(schedules).to_have_count(len(rooms))
        await expect(schedules.nth(2).locator(".track")).to_contain_text("18°")
        await fits(panel, editing=False)
        await schedules.nth(2).click()
        await expect(panel.locator(".sheet-picker ha-button")).to_have_text("Bureau 2")
        await expect(
            panel.locator(".week .selected").get_by_role("button")
        ).to_have_accessible_name(re.compile("^Lundi"))
        await expect(panel.locator(".profile").first).to_be_visible()
        await panel.get_by_role("button", name="Toutes les pièces", exact=True).click()
        await expect(panel.locator(".schedules-view .selected")).to_have_text("Lun")
        assert not streams()
        await nav.locator('a[href="/climate-manager/analysis"]').click()
        rows = panel.locator(".heat-view .comparison-row")
        await expect(rows).to_have_count(len(rooms))
        await expect(rows.first.locator(".heat-track span").first).to_be_attached()
        await expect(panel.locator(".learning-total")).to_contain_text("0/")
        await expect(panel.locator(".heat-row .learning-status:visible")).to_have_count(
            0
        )
        assert any(
            isinstance(msg, dict)
            and msg.get("type") == "climate_manager/learning"
            and msg.get("compact") is True
            for msg in frames
        )
        await fits(panel, editing=False)
        assert len(streams()) == 1
        assert urljoin(url + module, "analysis.js") in scripts
        assert set(streams()[0]["entity_ids"]) == {r["climate"] for r in rooms}
        await panel.get_by_role("button", name="7 j", exact=True).click()
        await expect(rows.first.locator(".totals strong")).to_have_text("1 h 00")
        await expect(rows.first.locator(".unknown").first).to_be_attached()
        await expect(rows.first.locator(".heating")).to_have_count(2)
        await expect(rows.nth(1).locator(".totals small")).to_have_text("50 %")
        await expect(rows.nth(2).locator(".totals small")).to_have_text("—")
        await expect(rows.nth(3).locator(".totals strong")).to_have_text("< 1 min")
        await expect(rows.nth(3).locator(".totals small")).to_have_text("100 %")
        await expect(rows.nth(4).locator(".totals strong")).to_have_text("0 min")
        await expect(rows.nth(1).locator(".totals small")).to_have_attribute(
            "title", "Chauffe en % du temps connu"
        )
        # A fifteen-second overlap must be selectable even on a week-long wave.
        summary = panel.locator(".heat-summary")
        await summary.get_by_role("button", name=re.compile("Pic · 2 pièces")).click()
        await expect(summary.locator("time")).to_have_text(
            (start + timedelta(minutes=600)).strftime("%d/%m · %H:%M")
        )
        await expect(summary.locator("h2")).to_have_text("2 pièces en chauffe")
        hot = panel.locator('.heat-row[data-activity="heating"] .room-label')
        await expect(hot).to_have_text([rooms[1]["name"], rooms[3]["name"]])
        slider = summary.get_by_role("slider")
        await slider.press("ArrowRight")
        await expect(hot).to_have_text([rooms[1]["name"]])
        await expect(rows.nth(1).locator(".totals small")).to_have_text("50 %")
        if width < 600:
            await page.set_viewport_size({"width": 820, "height": 1180})
            await expect(hot).to_have_text([rooms[1]["name"]])
            await fits(panel, editing=False)
            await slider.tap()
            await page.set_viewport_size({"width": width, "height": 920})
        else:
            await slider.click()
        await expect(summary.locator("h2")).to_have_text("Sans données")
        await expect(hot).to_have_count(0)
        await expect(rows.nth(1).locator(".totals small")).to_have_text("50 %")
        await summary.get_by_role("button", name="Revenir à maintenant").click()
        await expect(panel.locator(".heat-view.pinned")).to_have_count(0)
        await fits(panel, editing=False)
        await rows.first.locator(".heat-track").click()
        await panel.locator("ha-chart-base").wait_for()
        await expect(panel.locator(".thermal")).to_be_visible()
        begin = perf_counter()
        if width < 600:
            await page.set_viewport_size({"width": 820, "height": 920})
        await panel.get_by_role("button", name="Jour précédent").click()
        if width < 600:
            await page.set_viewport_size({"width": width, "height": 920})
        chart = panel.locator("ha-chart-base")
        await panel.get_by_role("button", name="Chauffe · 1 h 00").wait_for()
        await expect(panel.locator(".thermal")).to_have_count(0)
        await chart.locator("canvas").first.wait_for()
        assert await chart.locator("canvas").first.evaluate(
            "c => c.width >= c.clientWidth * 2 && c.height >= c.clientHeight * 2"
        )
        await page.wait_for_timeout(350)
        await page.screenshot(path=tmp_path / "history.png")
        why = panel.locator(".explanation")
        detail = why.get_by_role("button", name="Détail de la décision")
        close = panel.locator(".drawer").get_by_role("button", name="Fermer")
        drawer = panel.locator(".decision-rules")
        previous = drawer.get_by_role("button", name="Décision précédente")
        following = drawer.get_by_role("button", name="Décision suivante")
        clock = drawer.locator(".decision-nav strong")
        await expect(why).not_to_contain_text("Journal des décisions")
        await expect(why).not_to_contain_text("Voir les règles")
        await expect(why.locator(".proof")).to_have_count(0)
        await detail.scroll_into_view_if_needed()
        original_plot = await chart.bounding_box()
        await detail.click()
        if width >= 600:
            plot = await chart.bounding_box()
            side = await panel.locator(".drawer").bounding_box()
            assert plot == original_plot
            assert plot["x"] < side["x"] < plot["x"] + plot["width"]
            handle = panel.locator(".drawer .resize")
            await handle.press("ArrowRight")
            assert (await panel.locator(".drawer").bounding_box())["width"] < side[
                "width"
            ]
            assert await chart.bounding_box() == original_plot
            await expect(following).to_be_disabled()
        await expect(drawer).not_to_contain_text("Consigne conforme")
        await expect(drawer).not_to_contain_text("Consigne relevée")
        await expect(following).to_be_disabled()
        await previous.click()
        await expect(clock).to_have_text("10:40:00")
        await expect(drawer).to_contain_text("Confirmation en attente")
        await expect(panel.locator(".cursor")).to_have_text("10:40")
        await following.click()
        await expect(clock).to_have_text("10:41:00")
        await close.click()
        assert await chart.bounding_box() == original_plot
        await panel.locator(".cursor").click()
        await expect(panel.locator(".incident")).to_have_count(0)
        alerts = panel.locator(".control-alerts")
        await alerts.locator("summary").click()
        await alerts.locator("button").first.click()
        await expect(why).to_contain_text("Thermostat ou consigne indisponible")
        await detail.click()
        await expect(clock).to_have_text("05:11:00")
        await previous.click()
        await expect(previous).to_be_disabled()
        await expect(clock).to_have_text("05:10:00")
        await close.click()
        await panel.locator(".cursor").click()
        print(f"{engine} history: {(perf_counter() - begin) * 1000:.0f} ms")
        assert len(streams()) == 4
        query = streams()[-1]
        assert set(query["entity_ids"]) == {
            sensor,
            "sensor.humidity_0",
            "climate.room_0",
            "input_number.limit",
        }
        assert dt_util.parse_datetime(query["start_time"]) == start - timedelta(
            milliseconds=1
        )
        assert query["significant_changes_only"] is False
        # The wave follows actual HVAC activity, independent of setpoint gaps.
        wave = panel.locator(".wave")
        active = wave.locator(".heating")
        await expect(active).to_have_count(2)
        assert await active.evaluate_all("nodes => nodes.map(n => n.title)") == [
            "05:05 – 05:30 · En chauffe",
            "09:10 – 09:45 · En chauffe",
        ]
        await expect(wave.locator(".unknown")).to_have_count(1)
        assert await chart.evaluate(
            """(el, start) => el.data.find(s => s.id === 'target').data
                .filter(([t]) => t < start + 326 * 60000)
                .map(([t, v]) => [(t - start) / 60000, v])""",
            start.timestamp() * 1000,
        ) == [
            [310, 20.5],
            [311, 20.5],
            [311, None],
            [312, 20.5],
            [315, 21],
            [320, 21],
            [320, None],
            [325, 20.5],
        ]
        heat = panel.get_by_role("button", name="Chauffe · 1 h 00")
        await heat.click()
        await expect(wave).to_be_hidden()
        await heat.click()
        target = panel.locator(".keys ha-button").filter(has_text="Consigne")
        await target.click()
        await expect(active).to_have_count(2)
        await expect(panel.locator(".change")).to_be_hidden()
        await target.click()
        await expect(panel.locator(".change")).to_have_text("10:40 · -1 °C")

        # Both the chart and its native tooltip must use HA time even when
        # the browser is in a different time zone.
        assert await chart.evaluate(
            """(el, value) => {
                const axis = el.options.xAxis[0];
                return [axis.axisLabel.formatter(value),
                        axis.axisPointer.label.formatter({ value })];
            }""",
            (start + timedelta(minutes=560)).timestamp() * 1000,
        ) == ["09:20", "09:20"]
        # Consecutive snapshots with the same profile remain individually accessible.
        for minute, message, value in [
            (310, "Pilotage manuel", "20,5 °C"),
            (311, "Thermostat ou consigne indisponible", "—"),
            (315, "Pilotage manuel", "21 °C"),
            (400, "Ouverture · Baie du séjour", "18 °C"),
            (640, "Confirmation en attente", "18 °C"),
            (641, "Pourquoi 18 °C", "18 °C"),
        ]:
            await chart.evaluate(
                """(el, start) => el.dispatchEvent(new CustomEvent("chart-select",
                    {detail: {start}}))""",
                (start + timedelta(minutes=minute)).timestamp() * 1000,
            )
            await expect(panel.locator(".explanation")).to_contain_text(message)
            await expect(target).to_contain_text(value)
            if minute == 640:
                await expect(why).to_contain_text("prend le relais")
            if minute == 400:
                await detail.click()
                await expect(drawer).to_contain_text(message)
                await close.click()
        await fits(panel, editing=False)
        await detail.click()
        await previous.click()
        await previous.click()
        await expect(clock).to_have_text("09:20:30")
        await expect(drawer.locator(".decision-result")).to_contain_text(
            "Confirmation du thermostat"
        )
        await previous.focus()
        await page.keyboard.press("ArrowLeft")
        await expect(clock).to_have_text("09:20:00")
        strip = drawer.locator(".decision-strip")
        if width < 600:
            await expect(strip).to_be_visible()
            marker = await strip.evaluate(
                'el => parseFloat(el.style.getPropertyValue("--marker"))'
            )
            assert marker == pytest.approx(560 / 14.4)
        else:
            await expect(strip).to_be_hidden()
        await expect(panel.locator(".cursor")).to_have_text("09:20")
        await expect(why.locator(".decision-flow")).to_contain_text("18 °C")
        await expect(why.locator(".decision-flow")).to_contain_text("19 °C")
        await expect(why).to_contain_text("Séchage")
        await page.screenshot(path=tmp_path / "rule-decision.png")
        await expect(panel.locator(".explanation")).to_contain_text("Pourquoi 19 °C")
        await expect(panel.locator(".rule-info").first).to_contain_text(
            "Humidité 66 % > 60"
        )
        await expect(panel.locator(".rule-info").first).to_contain_text(
            "Créneau Éco actif"
        )
        await drawer.locator(".other-rules summary").click()
        await drawer.locator(".other-rules .rule-button").first.click()
        await expect(drawer.locator(".other-rules .rule-info").first).to_be_visible()
        await fits(panel, editing=False)
        await close.click()
        humidity_button = panel.get_by_role("button", name="Humidité · 66 %")
        await expect(panel.locator(".keys .muted-series")).to_have_count(1)
        await humidity_button.click()
        await expect(panel.locator(".keys .muted-series")).to_have_count(0)
        assert (
            await chart.evaluate(
                "el => el.data.find(s => s.id === 'humidity').yAxisIndex"
            )
            == 1
        )
        await page.wait_for_timeout(300)
        await page.screenshot(path=tmp_path / "humidity.png")
        await fits(panel, editing=False)
        assert len(streams()) == 4
        # A single click opens HA's calendar, including on mobile. Cancelling
        # must preserve the current history stream and the selected decision.
        date_input = panel.locator(".dates ha-date-input")
        visible = await date_input.bounding_box()
        arrows = panel.locator(".dates > ha-icon-button")
        await expect(arrows).to_have_count(2)
        if width < 600:
            await expect(arrows.first).to_be_hidden()
        else:
            for arrow in await arrows.all():
                rect = await arrow.bounding_box()
                assert min(rect["width"], rect["height"]) >= 44
                assert abs(rect["y"] + rect["height"] / 2 - (visible["y"] + 28)) <= 1
        await date_input.click()
        picker = page.locator("ha-dialog-date-picker")
        calendar = picker.locator("calendar-date")
        await expect(calendar).to_be_visible()
        await expect(panel.locator("ha-dialog")).to_have_count(0)
        await expect(calendar).to_have_js_property("value", start.date().isoformat())
        await expect(calendar).to_have_js_property(
            "max", (start.date() + timedelta(days=1)).isoformat()
        )
        await picker.get_by_role("button", name="Annuler").click()
        await expect(picker).to_be_hidden()
        await expect(panel.locator(".explanation")).to_contain_text("Pourquoi 19 °C")
        assert len(streams()) == 4
        await date_input.click()
        chosen = start.replace(day=2 if start.day == 1 else 1)
        await (
            calendar.get_by_role("button")
            .filter(has_text=re.compile(f"^{chosen.day}$"))
            .click()
        )
        await picker.get_by_role("button", name="OK", exact=True).click()
        await expect(picker).to_be_hidden()
        await expect(date_input).to_have_js_property("value", chosen.date().isoformat())
        await chart.or_(
            panel.get_by_text("Aucune mesure enregistrée pour cette journée.")
        ).wait_for()
        assert len(streams()) == 5
        assert dt_util.parse_datetime(
            streams()[-1]["start_time"]
        ) == chosen - timedelta(milliseconds=1)
        await panel.locator('nav a[href="/climate-manager/rooms"]').click()
        await page.wait_for_timeout(150)
        unsubscribed = {
            msg["subscription"]
            for msg in frames
            if isinstance(msg, dict) and msg.get("type") == "unsubscribe_events"
        }
        assert {m["id"] for m in streams()} <= unsubscribed
        assert not errors
        await browser.close()


async def wait_for_chart_size(chart):
    """The canvas can match the card midway through its padding transition."""
    await chart.evaluate("""async el => {
        const card = el.closest("ha-card");
        for (let i=0; i<120; i++) {
            await new Promise(requestAnimationFrame);
            if (card.getAnimations().some(a => a.transitionProperty?.startsWith("padding"))) continue;
            if (el.chart?.getWidth() === el.clientWidth && el.chart?.getHeight() === el.clientHeight) return;
        }
        throw Error("Resize timeout");
    }""")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("engine", "sizes"),
    [
        ("chromium", [(1440, 900), (1024, 768)]),
        ("webkit", [(390, 844), (820, 1180), (1180, 820), (320, 690)]),
    ],
)
async def test_analysis_layout(climate_server, monkeypatch, tmp_path, engine, sizes):
    """Align the plots, reported heating and historical profiles across rotations."""
    from test_learning import rise

    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    room = dict(setup_rooms(hass)[0], name="Chambre Émilie", rules=[])
    await manager.replace(0, {**manager.config, "rooms": [room]})
    await hass.async_block_till_done()
    climate = room["climate"]
    sensor = manager.snapshot()["analysis"][room["id"]]["sensor"]
    attrs = hass.states.get(climate).attributes
    decision = hass.states.get(sensor).attributes
    start = dt_util.start_of_local_day() - timedelta(days=1)
    for minute, label, value in [
        (0, "Nuit", 19.5),
        (528, "Confort", 20.5),
        (813, "Confort", 20.5),
    ]:
        hass.states.async_set(
            sensor,
            "schedule",
            dict(
                decision,
                profile_name=label,
                plan="Standard",
                target=value,
                actual=value,
                base_target=value - 0.5,
                tolerance=0.5,
                correction=0.5,
                correction_reason="Froid extérieur",
                pending=False,
                profile_style={"color": "#e87823"} if minute == 813 else None,
                command=minute,
            ),
            timestamp=(start + timedelta(minutes=minute)).timestamp(),
        )
    for minute in range(0, 845, 10):
        temperature = 19.5 + min(1, max(0, minute - 530) / 55)
        hass.states.async_set(
            climate,
            "heat",
            dict(
                attrs,
                current_temperature=round(temperature + (minute % 90 - 40) / 220, 1),
                current_humidity=60 + minute // 30 % 3,
                hvac_action="heating"
                if minute % 150 < 40 or 530 <= minute < 600
                else "idle",
            ),
            timestamp=(start + timedelta(minutes=minute)).timestamp(),
        )
        if 600 <= minute < 630:
            # A burst of changes shorter than a pixel used to paint a solid block.
            heating = hass.states.get(climate).attributes
            for second in range(1, 600, 30):
                stamp = (start + timedelta(minutes=minute, seconds=second)).timestamp()
                hass.states.async_set(climate, "unavailable", timestamp=stamp)
                hass.states.async_set(climate, "heat", heating, timestamp=stamp + 0.72)
    await hass.async_block_till_done()
    await get_instance(hass).async_block_till_done()
    model = manager.learning.models[room["id"]]
    for i in range(7):
        rise(model, int(start.timestamp() // 86400) - 7 + i, 45)
    model.history["peaks"] = [
        {"time": start.timestamp(), "gain": 0.3, "lag": 25, "overshoot": 0.3}
    ]
    model.history["cooling"] = [
        {"time": start.timestamp(), "rate": 0.2, "air": 20, "outdoor": 5}
    ]
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        width, height = sizes[0]
        page = await browser.new_page(
            viewport={"width": width, "height": height},
            has_touch=engine == "webkit",
            is_mobile=engine == "webkit",
            locale="fr-FR",
            service_workers="block",
        )
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(10000)
        await page.clock.set_fixed_time(start + timedelta(hours=14, minutes=4))
        panel = await open_panel(page, hass, url, path="/analysis/room_0")
        chart = panel.locator("ha-chart-base")
        periods = panel.locator(".period")
        await expect(periods).to_have_count(2)
        await expect(periods.first).to_have_accessible_name(
            "00:00 – 08:48 · Nuit · 19,5 °C"
        )
        await expect(panel.locator(".change")).to_have_text("08:48 · +1 °C")
        # 310 minutes minus 60 interruptions of 720 ms, rounded only for display.
        await expect(
            panel.get_by_role("button", name="Chauffe · 5 h 09")
        ).to_be_visible()
        await expect(panel.locator(".wave .unknown")).to_have_count(60)
        await chart.locator("canvas").first.wait_for()
        for width, height in sizes:
            await page.set_viewport_size({"width": width, "height": height})
            await expect(chart).to_be_visible()
            await wait_for_chart_size(chart)
            await page.screenshot(path=tmp_path / f"analysis-{width}.png")
            await fits(panel, editing=False)
            await expect(panel.locator(".wave .heating").first).to_be_visible()
            # A resize can replace all strokes between Playwright's selection
            # and measurement. Read the current nodes and boxes in one JS call.
            assert await panel.evaluate("""el => {
                const strokes = [...el.shadowRoot.querySelectorAll(".wave i")];
                const boxes = strokes.map(s => s.getBoundingClientRect());
                return boxes.length > 10 && boxes.every((box, i) =>
                    i === 0 || box.left > boxes[i - 1].right + 0.5);
            }""")
            assert await panel.locator(".keys").evaluate(
                "el => [...el.children].every(n => n.scrollWidth <= n.clientWidth + 1)"
            )
            offset = await chart.evaluate(
                """el => {
                  const left = el.getBoundingClientRect().left;
                  const t = el.data.find(s => s.id === "target").data[1][0];
                  const x = el.chart.convertToPixel({xAxisIndex:0}, t) + left;
                  const band = el.closest(".plot").querySelector(".period");
                  return x - band.getBoundingClientRect().right;
                }"""
            )
            assert abs(offset) < 2, (width, offset)
            if width in (820, 1180):
                detail = panel.get_by_role("button", name="Détail de la décision")
                await detail.scroll_into_view_if_needed()
                before = await chart.bounding_box()
                await detail.click()
                side = panel.locator(".drawer")
                await expect(
                    side.get_by_role("button", name="Fermer")
                ).to_be_in_viewport(ratio=1)
                await expect(side.locator(".decision-content")).not_to_contain_text(
                    "null"
                )
                await expect(side.locator(".decision-content")).to_contain_text(
                    "Plage de "
                )
                await expect(side.locator(".decision-content")).to_contain_text(
                    "Froid extérieur · +0,5 °C"
                )
                await page.screenshot(path=tmp_path / f"decision-{width}.png")
                overlay = await side.bounding_box()
                if await panel.evaluate("el => el.narrow"):
                    assert overlay["width"] == width
                else:
                    assert before["x"] < overlay["x"] < before["x"] + before["width"]
                assert await chart.bounding_box() == before
                await side.get_by_role("button", name="Fermer").click()
                assert await chart.bounding_box() == before
        # A selection only moves markers. Recreating these elements loses focus
        # and sends the full day's data back through the HA chart on each click.
        original = await chart.evaluate_handle("""el => {
            const plot = el.closest(".plot");
            return [el.data, plot.querySelector(".period"), plot.querySelector(".wave i")];
        }""")
        await chart.click(position={"x": 90, "y": 120})
        await expect(panel.locator(".explanation h2")).to_have_text(
            "Pourquoi 19,5 °C ?"
        )
        await periods.last.click()
        await expect(panel.locator(".explanation h2")).to_have_text(
            "Pourquoi 20,5 °C ?"
        )
        await periods.first.focus()
        await periods.first.press("Enter")
        await expect(periods.first).to_be_focused()
        await expect(periods.first).to_have_attribute("aria-pressed", "true")
        await expect(periods.last).to_have_attribute("aria-pressed", "false")
        await expect(panel.locator(".explanation h2")).to_have_text(
            "Pourquoi 19,5 °C ?"
        )
        await panel.locator(".cursor").click()
        await expect(panel.locator(".explanation h2")).to_have_text(
            "Pourquoi 20,5 °C ?"
        )
        assert await chart.evaluate(
            "(el, [data, band, bar]) => el.data === data && band.isConnected && bar.isConnected",
            original,
        )
        await panel.locator(".keys ha-button").filter(has_text="Humidité").click()
        await page.wait_for_timeout(350)
        await page.screenshot(path=tmp_path / "wet.png")
        await fits(panel, editing=False)
        assert not errors
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1380), ("webkit", 390)])
async def test_adjustment_history(climate_server, monkeypatch, tmp_path, engine, width):
    """Compare successive weather decisions in Recorder with today's fixed profile."""
    from custom_components.climate_manager.adaptive import AdaptiveTarget
    from custom_components.climate_manager.physics import ComfortEstimate
    from custom_components.climate_manager.strategy import Heating

    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    room = dict(setup_rooms(hass)[0], name="Séjour", rules=[])
    await manager.replace(0, {**manager.config, "rooms": [room]})
    await hass.async_block_till_done()
    sensor = manager.snapshot()["analysis"][room["id"]]["sensor"]
    attrs = hass.states.get(sensor).attributes
    start = dt_util.start_of_local_day() - timedelta(days=1)
    adaptive = AdaptiveTarget("home", 20.5, 0.5)
    decision = Heating().decide({}, "schedule", "home", 20.5, None, None)
    for minute in range(0, 40, 5):
        stamp = (start + timedelta(hours=12, minutes=minute)).timestamp()
        weather = ComfortEstimate(0.48, 0.12 if minute >= 15 else 0.3)
        if minute == 5:
            weather = ComfortEstimate(cold_status="missing", solar_status="learning")
        if minute == 35:
            weather = ComfortEstimate(0.25, 0.15)
        result = adaptive.apply(
            decision, room, None, 10, stamp, lambda *_, value=weather: value
        )
        recorded = dict(attrs, profile_name="Confort", tolerance=0.5, pending=False)
        result.publish(recorded)
        recorded["actual"] = recorded["target"]
        recorded["analysis"] = dict(
            attrs["analysis"], slot="home", planned=20.5, planned_name="Confort"
        )
        if minute:
            recorded["analysis"]["adjustment"] = adaptive.trace
        hass.states.async_set(sensor, "schedule", recorded, timestamp=stamp)
    await hass.async_block_till_done()
    await get_instance(hass).async_block_till_done()
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 844},
            is_mobile=width < 600,
            has_touch=width < 600,
            color_scheme="dark" if width < 600 else "light",
            service_workers="block",
        )
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        await page.clock.set_fixed_time(start + timedelta(hours=13))
        panel = await open_panel(page, hass, url, path="/analysis/room_0")
        await panel.get_by_role("button", name="Détail de la décision").click()
        fold = panel.locator(".decision-content .adjustment")
        await expect(fold.locator("summary")).to_have_text("Ajustement de la consigne")
        await expect(fold.locator(".adjustment-body")).to_be_hidden()
        await fold.locator("summary").click()
        await expect(fold).to_contain_text("Encore 25 min")
        await expect(fold.locator(".adjustment-row strong")).to_have_text(
            ["+0,25 °C", "−0,15 °C", "+0,1 °C", "+0,5 °C", "−0,4 °C", "0,35 °C"]
        )
        await page.screenshot(path=tmp_path / "hold.png", animations="disabled")
        back = panel.get_by_role("button", name="Décision précédente")
        await back.click()
        await expect(fold.locator(".adjustment-result")).to_contain_text("21 °C")
        await expect(fold).to_contain_text("monte de 0,5 °C")
        await page.screenshot(path=tmp_path / "applied.png", animations="disabled")
        for remaining in (5, 10, 15):
            await back.click()
            await expect(fold.locator(".adjustment-result")).to_contain_text(
                f"Encore {remaining} min"
            )
        await back.click()
        await expect(fold.locator(".adjustment-body")).to_be_visible()
        await expect(fold.locator(".adjustment-row strong")).to_have_text(
            ["+0,48 °C", "−0,3 °C", "+0,18 °C", "0,35 °C"]
        )
        await expect(fold).to_contain_text("Consigne maintenue à 20,5 °C")
        await expect(fold).to_contain_text("inférieur au seuil")
        assert await fold.evaluate("d => d.scrollWidth <= d.clientWidth + 1")
        await page.screenshot(path=tmp_path / "unchanged.png", animations="disabled")
        await back.click()
        await expect(fold).to_contain_text("Mesure indisponible")
        await expect(fold).to_contain_text("Apprentissage insuffisant")
        await back.click()
        await expect(fold).to_contain_text("n’a pas été enregistré")
        await expect(fold.locator(".adjustment-row")).to_have_count(0)
        assert not errors
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "width"), [("chromium", 1280), ("webkit", 390)])
async def test_forecast_overlay(climate_server, monkeypatch, tmp_path, engine, width):
    """Same nine hours of Recorder data, different forecast origins."""
    from test_physics import train

    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    room = dict(setup_rooms(hass)[0], name="Séjour", rules=[])
    await manager.replace(
        0,
        {
            **manager.config,
            "rooms": [room],
            "outdoor_temperature_sensor": "sensor.outside",
            "solar_irradiance_sensor": "sensor.sun",
        },
    )
    await hass.async_block_till_done()
    source = manager.snapshot()["analysis"][room["id"]]["sensor"]
    start = dt_util.start_of_local_day() - timedelta(days=1)
    ms = round(start.timestamp() * 1000)
    for minute in range(0, 541, 15):
        ts = start.timestamp() + minute * 60
        target = 18.5 if 150 <= minute < 420 else 21
        if minute in (0, 150, 195, 420):
            manual = minute == 420
            hass.states.async_set(
                source,
                "manual" if manual else "schedule",
                dict(
                    room_id=room["id"],
                    target=None if manual else target,
                    actual=target,
                    manual=manual,
                    profile_name="Éco" if minute else "Confort",
                    command=minute,
                    fault=minute in (150, 420),
                    error="Thermostat indisponible" if minute in (150, 420) else None,
                ),
                timestamp=ts,
            )
        air = (
            18.5 + minute / 60
            if minute < 150
            else 21 - (minute - 150) / 180
            if minute < 420
            else 19.5 + (minute - 420) / 80
        )
        hass.states.async_set(
            room["climate"],
            "heat",
            dict(
                current_temperature=round(air, 2),
                current_humidity=51,
                temperature=target,
                hvac_action="heating" if air < target else "idle",
            ),
            timestamp=ts,
        )
        # At 150 minutes the previous reading is stale, and the next is still in the future.
        if minute not in (135, 150):
            hass.states.async_set(
                "sensor.sun",
                str(100 + minute),
                {"unit_of_measurement": "W/m²"},
                timestamp=ts,
            )
        hass.states.async_set(
            "sensor.outside",
            str(4 + minute / 60),
            {"unit_of_measurement": "°C"},
            timestamp=ts,
        )
    await hass.async_block_till_done()
    await get_instance(hass).async_block_till_done()
    manager.learning.models[room["id"]] = train()
    async with async_playwright() as pw:
        browser = await getattr(pw, engine).launch(
            executable_path=os.getenv(engine.upper() + "_PATH")
        )
        page = await browser.new_page(
            viewport={"width": width, "height": 920},
            is_mobile=width < 600,
            has_touch=width < 600,
            color_scheme="dark" if width < 600 else "light",
            service_workers="block",
        )
        errors, frames = [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on(
            "websocket",
            lambda ws: ws.on("framesent", lambda msg: frames.append(json.loads(msg))),
        )
        page.set_default_timeout(10000)
        await page.clock.set_fixed_time(start + timedelta(hours=9))
        panel = await open_panel(
            page,
            hass,
            url,
            path="/analysis/room_0",
            group="system-users" if width < 600 else "system-admin",
        )
        chart = panel.locator("ha-chart-base")
        await expect(panel.locator(".period")).to_have_count(3)
        toggle = panel.get_by_role("button", name="Prévision", exact=True)
        details = panel.locator(".forecast-details")

        def calls():
            return [
                x
                for x in frames
                if isinstance(x, dict) and x.get("type") == "climate_manager/forecast"
            ]

        async def select(minute):
            await chart.evaluate(
                """(el,t)=>el.dispatchEvent(new CustomEvent('chart-select',
                {detail:{start:t}}))""",
                ms + minute * 60000,
            )

        await expect(details).to_be_hidden()
        assert not calls()

        async def check_plot():
            await expect(panel.locator(".incident, .forecast-legend")).to_have_count(0)
            await expect(alerts.locator("summary")).to_have_text(
                "2 alertes de pilotage"
            )
            assert await chart.evaluate("""el => {
                const s = el.data.find(s => s.id === 'target');
                return [s.color, s.lineStyle.type, s.lineStyle.width];
            }""") == ["#f28512", "dashed", 2]

        alerts = panel.locator(".control-alerts")
        await check_plot()
        await toggle.click()
        # Mean absolute errors from the continuous solution, 36 comparisons
        # per horizon. Only the starting conditions change between replays.
        for hours, error, origins in [
            (2, "0,32", [0, 120, 150, 270, 390, 420]),
            (1, "0,22", [0, 60, 120, 150, 210, 270, 330, 390, 420, 480]),
            (4, "0,49", [0, 150, 390, 420]),
        ]:
            if hours != 2:
                await (
                    panel.locator(".forecast-options")
                    .get_by_role("button", name=f"{hours} h")
                    .click()
                )
            await expect(details).to_contain_text(error + " °C d’écart en moyenne")
            await expect(panel.locator(".cursor")).to_be_hidden()
            await expect(details).to_contain_text("36 mesures comparées")
            await check_plot()
            await expect(details.locator(".forecast-values")).to_be_hidden()
            assert calls()[-1]["hours"] == hours
            points = calls()[-1]["origins"]
            assert [(p["at"] - ms) / 60000 for p in points] == origins
            assert [p["outdoor"] for p in points] == [4 + m / 60 for m in origins]
            assert [p.get("irradiance") for p in points] == [
                None if m == 150 else 100 + m for m in origins
            ]
            assert await chart.evaluate("""el=> {
                const s=el.data.find(s=>s.id==='forecast');
                return !s.showSymbol && s.data.filter((p,i)=>!i || s.data[i-1][1]===null);
            }""") == [[p["at"], p["air"]] for p in points]
            await fits(panel, editing=False)
            await page.wait_for_timeout(200)
            await page.screenshot(path=tmp_path / f"forecast-{width}-{hours}.png")
            if hours == 2:
                await details.locator("button").click()
                await expect(details.locator(".forecast-help")).to_be_visible()
                await details.locator("button").click()
                await select(0)
                await expect(details).to_contain_text("prévision indisponible")
                await select(150)
                await expect(details).to_contain_text("comme prévu")
                # The last forecast still owes its error at the exact reset.
                await select(120)
                await expect(details).to_contain_text(
                    "À 02:00, 0,5 °C de moins que prévu"
                )
                await panel.get_by_role("button", name="Prévoir jusqu’à").click()
                await expect(panel.locator(".forecast-controls")).to_contain_text(
                    "Prévision de 00:00 pour 02:00 · 2 h"
                )
                await panel.get_by_role("button", name="Prévoir jusqu’à").click()
                await select(374)
                await expect(panel.locator(".cursor")).to_have_text("06:15")
                await expect(details.locator(".forecast-air")).to_have_text(
                    "Mesurée 19,8 °C"
                )
                await expect(details).to_contain_text("0,5 °C de plus que prévu")
                await page.screenshot(path=tmp_path / "forecast-selected.png")
                await details.locator("button").click()
                await expect(details).to_contain_text(error + " °C d’écart en moyenne")
                await alerts.locator("summary").click()
                await expect(alerts.locator("button")).to_have_count(2)
                await alerts.locator("button").first.click()
                await expect(panel.locator(".cursor")).to_have_text("02:30")
                await panel.locator(".cursor").click()
        if width == 390:
            await page.set_viewport_size({"width": 320, "height": 750})
            await wait_for_chart_size(chart)
            await fits(panel, editing=False)
            await page.screenshot(path=tmp_path / "forecast-320-4.png")
        assert len(calls()) == 3
        await toggle.click()
        await expect(details).to_be_hidden()
        await check_plot()
        await alerts.locator("summary").click()
        await alerts.locator("button").last.click()
        await expect(panel.locator(".cursor")).to_have_text("07:00")
        assert not await chart.evaluate("el=>el.data.some(s=>s.id==='forecast')")
        assert not errors
        await browser.close()


@pytest.mark.asyncio
async def test_resume_analysis(climate_server, monkeypatch):
    """Interrupt the initial read, then let HA restore an established session."""
    hass, entry, url = climate_server
    monkeypatch.setattr(
        commands, "async_get_all_service_descriptions", AsyncMock(return_value={})
    )
    manager = entry.runtime_data
    await manager.replace(0, {**manager.config, "rooms": setup_rooms(hass)[:1]})
    await hass.async_block_till_done()
    async with async_playwright() as pw:
        browser = await pw.webkit.launch(executable_path=os.getenv("WEBKIT_PATH"))
        page = await browser.new_page(
            viewport={"width": 402, "height": 874},
            is_mobile=True,
            has_touch=True,
            service_workers="block",
        )
        errors, frames = [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on(
            "websocket",
            lambda ws: ws.on("framesent", lambda msg: frames.append(json.loads(msg))),
        )
        panel = await open_panel(page, hass, url, path="/analysis")
        await panel.get_by_role("button", name="6 h", exact=True).click()
        learning = panel.locator(".heat-view .learning-total")
        hint = learning.locator("strong")
        history = panel.locator(".heat-track span").first
        await expect(learning).to_be_visible()
        await expect(history).to_be_attached()
        frames.clear()
        # Remount the panel and drop the socket before its get can resolve.
        # The second interruption happens with all subscriptions already active.
        for remount in (True, False):
            await expect(hint).to_have_text("0/1")
            previous = await hint.evaluate_handle("el => el.firstChild")
            await panel.evaluate(
                """(el, remount) => {
                    const conn = el.ha.connection;
                    if (remount) {
                        const parent = el.parentNode;
                        el.remove();
                        parent.append(el);
                    }
                    conn.reconnect(true);
                }""",
                remount,
            )
            # A fresh learning event replaces the text without moving focus.
            await page.wait_for_function(
                "el => !el.isConnected", arg=previous, timeout=10000
            )
            await expect(learning).to_be_visible(timeout=10000)
            await expect(history).to_be_attached()
            await expect(panel.locator(".heat-view .selected")).to_have_text("6 h")
            await expect(panel.get_by_text("Réessayer")).to_have_count(0)
            sent = [msg["type"] for msg in frames if isinstance(msg, dict)]
            assert sent.count("climate_manager/get") == (2 if remount else 0)
            for stream in (
                "climate_manager/subscribe",
                "climate_manager/learning",
                "history/stream",
            ):
                assert sent.count(stream) == 1
            frames.clear()
        model = manager.learning.models["room_0"]
        model.interrupt()
        for i in range(7):
            rise(model, int(dt_util.now().timestamp() // 86400) - 7 + i, 45)
        manager.learning.changed()
        await expect(hint).to_have_text("1/1")
        await expect(learning).to_be_visible()
        await learning.click()
        await expect(
            panel.locator(".learning-list button .confidence-bars.medium")
        ).to_be_visible()
        await panel.locator(".drawer").get_by_role("button", name="Fermer").click()
        model.slow_heating = "slow"
        manager.learning.changed()
        await panel.locator(".heat-row .learning-status").click()
        await expect(panel.locator(".learning-list")).to_contain_text(
            "Chauffe insuffisante"
        )
        assert not errors
        await browser.close()
