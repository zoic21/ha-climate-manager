"""Browser tests against the same admin API shape exposed in Home Assistant."""

import os
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")
PANEL = Path(__file__).parents[1] / "custom_components/climate_manager/www/panel.js"

HARNESS = """
const app=document.body.appendChild(document.createElement('climate-manager-panel'));
window.db={config:{rooms:[],mode_entity:'',return_entity:''},revision:0,status:{}};
app.hass={
  config:{time_zone:'Europe/Paris'},
  states:{"climate.office":{attributes:{friendly_name:"Bureau",current_temperature:20}}},
  connection:{subscribeMessage:async cb=>{window.push=cb;return ()=>{};}},
  async callWS(msg) {
    if(msg.type==='climate_manager/save') {
      if(db.revision!==msg.revision)throw Error('Conflit de révision');
      db.config=structuredClone(msg.config);
      db.revision++;
      for(const r of db.config.rooms){
        db.status[r.id]={target:20.5,actual:19,profile:'home',source:'schedule',simulation:r.simulation};
      }
    }
    return structuredClone(db);
  }
};
"""


@pytest.mark.parametrize("width", [375, 1280])
def test_create_edit_and_compare(width):
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(
            viewport={"width": width, "height": 812}, locale="fr-FR"
        )
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("dialog", lambda d: d.accept())
        page.set_default_timeout(3000)
        page.set_content('<body style="margin:0;height:100vh"></body>')
        page.add_script_tag(path=str(PANEL))
        page.evaluate("()=>{" + HARNESS + "}")

        def click(text):
            page.get_by_role("button", name=text, exact=True).click()

        def fits():
            assert page.locator("main").evaluate(
                "(node)=>node.scrollWidth<=node.clientWidth"
            )

        click("Ajouter une pièce")
        page.get_by_label("Nom de la pièce").fill("Bureau")
        page.get_by_label("Thermostat").select_option("climate.office")
        fits()
        click("Ajouter une règle")
        page.get_by_label("Entité", exact=True).fill("sensor.humidity")
        page.get_by_role("combobox", name="Test", exact=True).select_option("above")
        page.get_by_label("Seuil").fill("57")
        click("Éditeur JSON")
        assert "humidity" in page.locator("textarea").input_value()
        click("Éditeur simple")
        click("Ouvrir le planning")
        click("Ajouter un créneau")
        page.get_by_label("Début").fill("07:00")
        page.get_by_label("Fin", exact=True).fill("09:00")
        click("Diviser")
        page.get_by_label("Cible").last.select_option("idle")
        page.get_by_role("checkbox", name="Mardi").check()
        click("Copier la journée")
        fits()
        click("Enregistrer")
        page.get_by_text("20,5 °C", exact=True).wait_for()
        room = page.evaluate("db.config.rooms[0]")
        assert room["simulation"] and room["name"] == "Bureau"
        assert room["rules"][0]["conditions"] == [
            {"condition": "numeric_state", "entity_id": "sensor.humidity", "above": 57}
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
        fits()
        click("Analyse")
        page.get_by_text("Température mesurée", exact=False).wait_for()
        click("Réglages")
        page.get_by_label("Nom de la pièce").fill("Nouveau")
        page.evaluate("push({revision:2,status:{}})")
        assert page.get_by_label("Nom de la pièce").input_value() == "Nouveau"
        assert page.get_by_role("alert").is_visible()
        assert not errors
        browser.close()
