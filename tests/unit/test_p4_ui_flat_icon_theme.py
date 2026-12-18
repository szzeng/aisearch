from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import xml.etree.ElementTree as ET

from photo_search.api.web import media_type_for_name, read_static

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "src" / "photo_search" / "web"


def test_shared_theme_bootstrap_modes_and_storage_fallbacks() -> None:
    node = shutil.which("node")
    assert node
    script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const attrs=new Map(), listeners={}, dom={}; let stored='system', denyRead=false, denyWrite=false;
const root={style:{},setAttribute(k,v){attrs.set(k,v)},removeAttribute(k){attrs.delete(k)},getAttribute(k){return attrs.get(k)||null}};
const mediaListeners=[];
const select={value:'',handlers:{},addEventListener(k,fn){this.handlers[k]=fn}};const favicon={href:''};
const document={documentElement:root,addEventListener(k,fn){dom[k]=fn},getElementById(id){return id==='appearance-mode'?select:id==='app-favicon'?favicon:null}};
const localStorage={getItem(k){if(denyRead)throw Error('blocked');return stored},setItem(k,v){if(denyWrite)throw Error('blocked');stored=v}};
const media={matches:false,addEventListener(k,fn){mediaListeners.push(fn)}};
const window={localStorage,matchMedia(){return media}};
vm.runInNewContext(fs.readFileSync('src/photo_search/web/theme.js','utf8'),{window,document});
dom.DOMContentLoaded();assert.equal(attrs.get('data-appearance'),'system');assert.equal(root.style.colorScheme,'light');assert.equal(root.getAttribute('data-theme'),'light');assert.ok(favicon.href.endsWith('favicon-light.svg'));
select.value='dark';select.handlers.change();assert.equal(root.getAttribute('data-theme'),'dark');assert.equal(stored,'dark');assert.ok(favicon.href.endsWith('favicon-dark.svg'));
media.matches=false;mediaListeners[0]();assert.equal(root.getAttribute('data-theme'),'dark','system changes do not override explicit theme');
select.value='light';select.handlers.change();assert.equal(root.getAttribute('data-theme'),'light');
select.value='system';select.handlers.change();assert.equal(root.getAttribute('data-theme'),'light');assert.equal(stored,'system');assert.ok(favicon.href.endsWith('favicon-light.svg'));
media.matches=true;mediaListeners[0]();assert.equal(root.getAttribute('data-theme'),'dark','system mode follows a live system change');assert.ok(favicon.href.endsWith('favicon-dark.svg'));
stored='garbage';window.PhotoSearchAppearance.set('system');
const c2={window:{localStorage:{getItem(){return 'bad'},setItem(){}},matchMedia(){return media}},document:{documentElement:{style:{},setAttribute(k,v){this[k]=v},removeAttribute(k){delete this[k]}},addEventListener(){},getElementById(){return null}}};vm.runInNewContext(fs.readFileSync('src/photo_search/web/theme.js','utf8'),c2);assert.equal(c2.window.PhotoSearchAppearance.get(),'system');
const c3={window:{localStorage:{getItem(){throw Error()},setItem(){throw Error()}},matchMedia(){return null}},document:{documentElement:{style:{},setAttribute(k,v){this[k]=v},removeAttribute(k){delete this[k]}},addEventListener(){},getElementById(){return null}}};vm.runInNewContext(fs.readFileSync('src/photo_search/web/theme.js','utf8'),c3);c3.window.PhotoSearchAppearance.set('dark');assert.equal(c3.window.PhotoSearchAppearance.get(),'dark');assert.equal(c3.document.documentElement['data-theme'],'dark');
"""
    result = subprocess.run([node, "-e", script], cwd=ROOT, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr


def test_pages_share_local_theme_and_approved_icon_sprite() -> None:
    pages = ("index.html", "search.html", "persons.html", "places.html", "map.html")
    for page in pages:
        source = (WEB / page).read_text(encoding="utf-8")
        assert "/web/theme.js?v=" in source
        assert "/web/assets/icons/sprite.svg" in source
        assert 'id="app-favicon"' in source
    home = (WEB / "index.html").read_text(encoding="utf-8")
    assert home.count('id="appearance-mode"') == 1
    assert all(f'<option value="{mode}">' in home for mode in ("system", "light", "dark"))
    symbols = ET.parse(WEB / "assets/icons/sprite.svg").getroot()
    ids = [element.attrib["id"] for element in symbols.iter() if "id" in element.attrib]
    assert len(ids) == len(set(ids))
    assert {"photos", "memories", "heart", "heart-filled", "collections", "person", "place", "map", "library", "search", "play", "close"} <= set(ids)
    references = set()
    for source in WEB.iterdir():
        if source.is_file() and source.suffix in {".html", ".js", ".css"}:
            import re
            references.update(re.findall(r"sprite\.svg#([A-Za-z0-9_-]+)", source.read_text(encoding="utf-8")))
    assert references <= set(ids), sorted(references - set(ids))
    assert "fetch(" not in (WEB / "theme.js").read_text(encoding="utf-8")
    for asset in ("theme.js", "assets/icons/sprite.svg", "assets/brand/logo-light.svg", "assets/brand/logo-dark.svg", "assets/brand/favicon-light.svg", "assets/brand/favicon-dark.svg"):
        assert (WEB / asset).is_file()
        assert read_static(asset), asset
    assert media_type_for_name("assets/icons/sprite.svg") == "image/svg+xml"
    for asset in (WEB / "assets").rglob("*.svg"):
        ET.parse(asset)


def test_replaced_ui_states_keep_their_semantics_and_theme_colors() -> None:
    app = (WEB / "app.js").read_text(encoding="utf-8")
    people = (WEB / "persons-albums.js").read_text(encoding="utf-8")
    styles = (WEB / "styles.css").read_text(encoding="utf-8")
    assert app.count('var semanticValue = element("dd")') == 2
    assert 'function setBackLabel(label)' in people and 'function svgIcon(name, className)' in people
    assert 'border: 1px solid var(--line);' in styles
