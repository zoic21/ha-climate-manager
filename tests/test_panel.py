"""Drive the actual HA frontend and Climate Manager WebSocket API on loopback."""

import json
import os
from unittest.mock import AsyncMock

import pytest
import yaml
from homeassistant.components.websocket_api import commands
from playwright.async_api import async_playwright, expect


async def open_panel(page, hass, url):
    user = await hass.auth.async_create_user("Test", group_ids=["system-admin"])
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
    await page.goto(url + "/climate-manager", wait_until="domcontentloaded")
    panel = page.locator("climate-manager-panel")
    await panel.locator("ha-card").first.wait_for()
    return panel


async def fits(panel, *, editing=True):
    assert await panel.evaluate("""el => [el, el.shadowRoot.querySelector('main'),
        ...el.shadowRoot.querySelectorAll('ha-card, article, footer')]
        .every(n => n.scrollWidth <= n.clientWidth + 1)""")
    if editing:
        await expect(panel.locator("footer")).to_be_in_viewport()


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
        page.on("pageerror", lambda e: errors.append(str(e)))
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

        async def section(name):
            await activate(panel.get_by_role("button", name=name).first)

        async def entity(section, name):
            await section.locator("ha-entity-picker").first.click()
            await page.get_by_text(name, exact=True).last.click()

        async def choose(section, option):
            await section.click()
            await section.get_by_text(option, exact=True).last.click()

        await click("Ajouter une pièce")
        room_name = panel.get_by_role("textbox", name="Nom de la pièce")
        await room_name.fill("Bureau")
        await entity(panel.locator("ha-form").first, "Bureau")
        await panel.get_by_text("Bureau", exact=True).first.wait_for()
        await click("Valider")
        await fits(panel)
        await section("Ouvertures")
        await entity(panel.locator("ha-entities-picker"), "Fenêtre")
        await panel.get_by_text("Fenêtre", exact=True).first.wait_for()
        await fits(panel)
        await click("Valider")
        await click("Ajouter une règle")
        rule = panel.locator(".conditions")
        await expect(rule.locator("ha-automation-condition")).to_be_visible()
        await expect(button("Éditeur simple")).to_have_count(0)
        await click("Ajouter une condition")
        await page.get_by_placeholder("Rechercher", exact=True).last.fill("numérique")
        await page.get_by_text("État numérique", exact=True).last.click()
        native = panel.locator("ha-automation-condition")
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
        await click("Éditeur JSON")
        await expect(rule.locator(".cm-content")).to_contain_text("sensor.humidity")
        await expect(rule.locator(".cm-content")).to_contain_text("58")
        await click("Éditeur Home Assistant")
        await click("Ajouter le planning de la pièce")
        dialog = panel.locator("ha-dialog")
        await choose(dialog.locator("ha-select"), "Éco")
        await dialog.get_by_role("button", name="Ajouter", exact=True).click()
        await dialog.wait_for(state="detached")
        await expect(native.get_by_role("heading")).to_have_count(2)
        await native.get_by_role("heading").last.click(position={"x": 10, "y": 8})
        await expect(
            native.get_by_role("button", name="Entité Planning de la pièce", exact=True)
        ).to_be_visible()
        assert "schedule.internal" not in hass.states.async_entity_ids()
        await fits(panel)
        await click("Valider")
        await expect(native).to_have_count(0)
        await section("Nouvelle règle")
        await expect(native.get_by_role("heading")).to_have_count(2)
        await panel.get_by_role("textbox", name="Nom de la règle").fill("Ne pas garder")
        await click("Annuler")
        # A profile change should immediately update the collapsed rule's target.
        await activate(
            panel.locator("ha-control-number-buttons").first.locator(".plus")
        )
        await expect(panel.get_by_role("spinbutton", name="Confort")).to_have_attribute(
            "aria-valuenow", "21"
        )
        await expect(button("Nouvelle règle Confort · 21 °C")).to_be_visible()
        # Move a new rule to the first position without editing the original.
        await click("Ajouter une règle")
        await panel.get_by_role("textbox", name="Nom de la règle").fill("Présence")
        await choose(panel.locator("ha-select").first, "1")
        await click("Ajouter le planning de la pièce")
        await dialog.get_by_role("button", name="Ajouter", exact=True).click()
        await dialog.wait_for(state="detached")
        await click("Valider")
        await expect(
            panel.locator(".sheet-side ha-list-item-button").first.get_by_role(
                "button", name="Présence"
            )
        ).to_be_visible()
        await section("Vacances")
        await activate(panel.locator("ha-switch"))
        await panel.get_by_role("spinbutton", name="Anticipation du retour").fill("3")
        await click("Valider")
        await expect(button("Vacances 16 °C · Retour anticipé de 3 h")).to_be_visible()
        await fits(panel)
        assert not entry.runtime_data.config["rooms"]
        await click("Planning")
        await expect(panel.get_by_role("tab", name="Plannings")).to_be_in_viewport(
            ratio=0.95
        )
        if mobile:
            await click("Voir la semaine")
        await click("Lundi")
        await fits(panel)
        await click("Ajouter un créneau")
        start = panel.get_by_role("textbox", name="Début")
        end = panel.get_by_role("textbox", name="Fin")
        await expect(end).to_have_value("24:00")
        await start.fill("25:10")
        await click("Valider")
        await expect(start).to_have_value("25:10")
        await start.fill("07:00")
        await end.fill("09:00")
        await click("Valider")
        await section("07:00 – 09:00")
        await click("Diviser")
        await expect(
            panel.get_by_role("textbox", name="Heure de séparation")
        ).to_have_value("08:00")
        await click("Valider")
        await section("08:00 – 09:00")
        await start.fill("07:30")
        await click("Valider")
        await panel.get_by_text("Chevauchement", exact=False).wait_for()
        await start.fill("08:00")
        await choose(panel.locator(".detail ha-select"), "Éco · 19 °C")
        await click("Valider")
        await expect(panel.locator(".free-slot")).to_have_count(2)
        await click("09:00 – 24:00 Éco par défaut")
        await expect(start).to_have_value("09:00")
        await expect(end).to_have_value("24:00")
        await click("Annuler")
        await click("Copier la journée")
        await activate(dialog.get_by_role("button", name="Mardi", exact=True))
        await activate(dialog.get_by_role("button", name="Copier", exact=True))
        await dialog.wait_for(state="detached")
        await click("Mardi")
        await expect(button("08:00 – 09:00 Éco")).to_be_visible()
        await fits(panel)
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
        await dialog.get_by_role("button", name="Ajouter", exact=True).click()
        await dialog.wait_for(state="detached")
        await click("Valider")
        await expect(native).to_have_count(0)
        await section("08:00 – 09:00")
        await click("Supprimer")
        await expect(button("Télétravail")).to_be_visible()
        await fits(panel)
        assert not entry.runtime_data.config["rooms"]
        await click("Enregistrer")
        await dialog.get_by_role("button", name="Enregistrer").click()
        await button("Réglages").wait_for()
        card = panel.locator("ha-card.compact")
        await expect(card.get_by_text("Pilotage actif", exact=True)).to_be_visible()
        await expect(card.locator(".timeline")).to_be_visible()
        measured = card.locator(".value strong").last
        await expect(measured).to_have_text("19 °C")
        await fits(panel, editing=False)
        # A sensor-only update must reach the card without a controller decision.
        hass.states.async_set(
            "climate.office",
            "heat",
            {
                **hass.states.get("climate.office").attributes,
                "current_temperature": 19.5,
            },
        )
        await expect(measured).to_have_text("19,5 °C")
        mode = card.get_by_role("switch", name="Pilotage automatique · Bureau")
        await expect(mode).to_be_checked()
        await activate(card.locator("ha-switch"))
        await expect(card.locator(".mode")).to_have_text("Manuel")
        await expect(card.locator(".value strong").first).to_have_text("18 °C")
        await activate(card.locator("ha-switch"))
        await expect(card.locator(".mode")).to_have_text("Auto")
        await expect(mode).to_be_checked()
        manager = entry.runtime_data
        room = manager.config["rooms"][0]
        assert room["name"] == "Bureau"
        assert room["strategy"] == "heating"
        assert room["profiles"]["home"] == {"temperature": 21, "tolerance": 0}
        assert (
            room["profiles"]["vacances"]["temperature"] == 16 and room["advance"] == 3
        )
        assert room["climate"] == "climate.office" and room["contacts"] == [
            "binary_sensor.window"
        ]
        assert [rule["nom"] for rule in room["rules"]] == ["Présence", "Nouvelle règle"]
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
        await panel.get_by_role("tab", name="Analyse").click()
        await panel.get_by_text(
            "climate.office · Consigne relevée", exact=False
        ).wait_for()
        await expect(panel.locator("ha-chart-base")).to_be_visible()
        await expect(panel.locator(".explanation .rule-button").first).to_contain_text(
            "Télétravail"
        )
        await fits(panel, editing=False)
        await panel.get_by_role("tab", name="Configuration").click()
        await fits(panel, editing=False)
        async with page.expect_download() as downloaded:
            await click("Exporter YAML")
        download = await downloaded.value
        backup = tmp_path / download.suggested_filename
        await download.save_as(backup)
        assert backup.suffix == ".yaml"
        assert yaml.safe_load(backup.read_text()) == {
            "version": 2,
            "config": manager.config,
        }
        await panel.get_by_role("tab", name="Pièces").click()
        await click("Options de la pièce")
        await activate(
            panel.locator("ha-dropdown-item").filter(has_text="Ajouter une pièce").last
        )
        await click("Annuler")
        await expect(panel.locator("footer")).to_be_hidden()
        await click("Créer un profil")
        await panel.get_by_role("textbox", name="Nom du profil").fill("Sport")
        await click("Valider")
        await panel.get_by_role("spinbutton", name="Sport").wait_for()
        await section("Pilotage")
        await room_name.fill("Nouveau")
        await click("Valider")
        await panel.get_by_role("tab", name="Vue d’ensemble").click()
        await expect(card.get_by_role("switch")).to_be_disabled()
        await click("Réglages")
        await section("Pilotage")
        # A concurrent save must warn the editor without overwriting local changes.
        await manager.replace(manager.revision, {**manager.config, "rooms": []})
        await panel.get_by_text(
            "Configuration modifiée ailleurs", exact=False
        ).wait_for()
        await expect(room_name).to_have_value("Nouveau")
        await click("Annuler")
        await click("Annuler")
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
        await expect(panel.locator("footer")).to_be_hidden()
        await upload()
        await click("Charger le brouillon")
        await dialog.wait_for(state="detached")
        await fits(panel)
        assert manager.config["rooms"] == []
        assert await panel.evaluate("el => el.config.rooms") == [room]
        # Reassignment requires explicit confirmation.
        await section("Pilotage")
        await expect(panel.locator("ha-form ha-switch")).to_have_count(0)
        await click("Valider")
        await click("Enregistrer")
        await dialog.get_by_role("button", name="Annuler").click()
        await dialog.wait_for(state="detached")
        await section("Pilotage")
        await entity(panel.locator("ha-form").first, "Chambre")
        await click("Valider")
        await click("Enregistrer")
        await dialog.get_by_role("button", name="Enregistrer").click()
        await button("Réglages").wait_for()
        assert manager.config["rooms"][0]["climate"] == "climate.bedroom"
        assert not manager.ctrl.status[manager.config["rooms"][0]["id"]]["manual"]
        # Sunday in the browser, Monday at 00:30 in Home Assistant.
        await page.clock.set_fixed_time("2026-12-20T23:30:00Z")
        await panel.get_by_role("tab", name="Pièces").click()
        await panel.get_by_role("tab", name="Vue d’ensemble").click()
        await expect(card.locator(".timeline")).to_have_attribute(
            "aria-label", "Planning du jour · Standard · Lundi"
        )
        cursor = await panel.locator("main").evaluate(
            'el => parseFloat(el.style.getPropertyValue("--now"))'
        )
        assert cursor == pytest.approx(30 / 14.4)
        assert not errors
        await browser.close()
