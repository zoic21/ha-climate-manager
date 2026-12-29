"""Edit a shared boundary and copy a week through the actual HA panel."""

import os
from unittest.mock import AsyncMock

import pytest
from benchmark_conditions import setup_rooms
from homeassistant.components.websocket_api import commands
from playwright.async_api import async_playwright, expect
from test_panel import fits, open_panel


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
        validate = drawer.get_by_role("button", name="Valider", exact=True)
        summary = drawer.locator(".changes > div")
        link = drawer.locator("ha-switch")
        save = panel.get_by_role("button", name="Enregistrer", exact=True)

        async def choose(form, option):
            select = form.locator("ha-select")
            await select.click()
            await select.get_by_text(option, exact=True).last.click()

        async def open_slot(interval):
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
        await validate.click()
        await open_slot("07:00 – 08:00")
        await expect(link).to_have_count(1)
        await link.click()
        end = drawer.get_by_role("textbox", name="Fin")
        await end.fill("09:00")
        await validate.click()
        await expect(drawer.locator("ha-alert")).to_contain_text("créneau suivant")
        await end.fill("08:20")
        await expect(summary).to_have_text(
            ["07:00 – 08:20 · Confort · 21 °C", "08:20 – 09:00 · Éco · 18 °C"]
        )
        await fits(panel)
        await validate.click()
        await open_slot("08:20 – 09:00")
        await link.click()
        await drawer.get_by_role("textbox", name="Début").fill("07:50")
        await expect(summary.first).to_have_text("07:00 – 07:50 · Confort · 21 °C")
        await drawer.get_by_role("button", name="Fermer", exact=True).click()
        await open_slot("08:20 – 09:00")
        await drawer.get_by_role("button", name="Diviser").click()
        await choose(drawer, "Température fixe")
        await drawer.get_by_role("spinbutton", name="Fixe").fill("19")
        await expect(summary.last).to_have_text("08:40 – 09:00 · Fixe · 19 °C")
        await validate.click()
        # A slot moved into a gap may extend its linked neighbour across a
        # third slot. Reject both directions before changing the local draft.
        for side, start, end, conflict in (
            (0, "10:00", "11:00", "08:40 – 09:00"),
            (1, "05:00", "06:00", "07:00 – 08:20"),
        ):
            await open_slot("08:20 – 08:40")
            await link.nth(side).click()
            await drawer.get_by_role("textbox", name="Début").fill(start)
            await drawer.get_by_role("textbox", name="Fin").fill(end)
            await validate.click()
            await expect(drawer.locator("ha-alert")).to_contain_text(conflict)
            await drawer.get_by_role("button", name="Fermer", exact=True).click()
        assert manager.revision == 1
        await save.click()
        await expect(save).to_be_hidden()
        day = await panel.evaluate("el => el.day")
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
        dialog = panel.locator("ha-dialog")
        copy = dialog.get_by_role("button", name="Copier", exact=True)
        await expect(dialog.locator("ha-alert li")).to_have_text(["Nuit", "Absent"])
        await expect(copy).to_be_disabled()
        await choose(dialog, "Bureau 2")
        await expect(dialog.locator("ha-alert")).to_be_hidden()
        await expect(copy).to_be_enabled()
        await copy.click()
        await expect(save).to_be_visible()
        assert manager.revision == 2
        await save.click()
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
