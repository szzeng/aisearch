"""Context timeline positioning and reverse paging in the shared UI."""
import shutil
import subprocess
from pathlib import Path


def test_context_window_and_reverse_paging():
    node = shutil.which("node")
    assert node is not None
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run([node, "tests/unit/photo_timeline_context_probe.js"], cwd=root,
                            capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert result.returncode == 0, result.stderr


def test_last_asset_seek_keeps_navigation_range():
    node = shutil.which("node")
    assert node
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs');
let source=fs.readFileSync('tests/unit/photo_timeline_context_probe.js','utf8').split('const host=new Element("div"),mount=')[0];
source += `
let navOptions, updates=[];
window.PhotoDateNavigation={mount:o=>{navOptions=o;return {update:r=>updates.push(r),sync(){},dispose(){}}}};
document.querySelector=()=>null;
const range={earliest:'2020-01-01',latest:'2024-01-01',position_total:3,position_revision:'v',position_months:[{month:'2024-01',count:3}],catalog_filter_revision:1,read_version:'r'};
const make=id=>({asset_id:id,anchor:'a'+id,group_key:'2024-01-01',date_state:'trusted',display_time:{value:'2024-01-01'}});
const host=new Element('div');
const mount=window.PhotoTimeline.mount({host,deferInitialLoad:true,scope:{kind:'all'},adapter:{positionNavigation:true,
 fetchPage:async p=>p.navigation_range?range:p.seek_position!==undefined?{assets:[make(3)],seek_asset_id:3,target_status:'found',previous_cursor:'a3',next_cursor:null,position_start:2,position_count:1,position_total:3,position_revision:'v',catalog_filter_revision:1,read_version:'r'}:{assets:[make(1),make(2)],next_cursor:'a2',catalog_filter_revision:1,read_version:'r'},
 renderAsset:item=>{const card=new Element('button');card.className='photo-timeline__card';card.scrollIntoView=()=>{};return card;}}});
(async()=>{await mount.setScope({kind:'all'});for(let i=0;i<10;i++)await Promise.resolve();
 assert(updates.includes(range),'initial range loaded');const count=updates.length;
 await navOptions.seekPosition(2,new AbortController().signal);for(let i=0;i<10;i++)await Promise.resolve();
 assert.equal(updates.length,count,'last position must not hide or reload its valid range');
 assert(host.querySelector('[data-asset-id="3"]'));mount.dispose();
})().catch(e=>{console.error(e);process.exitCode=1});`;
new Function('require','process','console','AbortController','setTimeout','clearTimeout',source)(require,process,console,AbortController,setTimeout,clearTimeout);
'''
    result = subprocess.run([node, "-e", script], cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert result.returncode == 0, result.stderr


def test_scrolling_to_end_synchronizes_last_visible_asset():
    node = shutil.which("node")
    assert node
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs');
let source=fs.readFileSync('tests/unit/photo_timeline_context_probe.js','utf8').split('const host=new Element("div"),mount=')[0];
source += `
let synced=[];
window.PhotoDateNavigation={atScrollEnd:s=>s.scrollHeight-s.clientHeight-s.scrollTop<=1,
 mount:o=>({update(){},sync:(date,pos)=>synced.push([date,pos]),dispose(){}})};
document.querySelector=()=>null;document.scrollingElement={scrollHeight:2000,clientHeight:800,scrollTop:400};
const host=new Element('div');rectPositions={1:100,2:220,3:340};
const rows=Array.from({length:3},(_,i)=>({asset_id:i+1,anchor:'a'+(i+1),group_key:'2024-01-01',date_state:'trusted',display_time:{value:'2024-01-01'}}));
const mount=window.PhotoTimeline.mount({host,deferInitialLoad:true,scope:{kind:'all'},adapter:{positionNavigation:true,
 fetchPage:async p=>p.navigation_range?{earliest:'2024-01-01',latest:'2024-01-01',position_total:3,position_revision:'v',position_months:[{month:'2024-01',count:3}],catalog_filter_revision:1,read_version:'r'}:{assets:rows,next_cursor:null,catalog_filter_revision:1,read_version:'r'},
 renderAsset:item=>{const card=new Element('button');card.className='photo-timeline__card';return card;}}});
(async()=>{await mount.setScope({kind:'all'});for(let i=0;i<10;i++)await Promise.resolve();
 events.scroll();assert.equal(synced.at(-1)[1],0,'ordinary scrolling uses the first visible item');
 document.scrollingElement.scrollTop=1200;events.scroll();assert.equal(synced.at(-1)[1],2,'bottom uses the final visible asset');
 document.scrollingElement.scrollTop=1100;events.scroll();assert.equal(synced.at(-1)[1],0,'scrolling up returns to the first visible item');
 mount.dispose();})().catch(e=>{console.error(e);process.exitCode=1});`;
new Function('require','process','console','AbortController','setTimeout','clearTimeout',source)(require,process,console,AbortController,setTimeout,clearTimeout);
'''
    result = subprocess.run([node, "-e", script], cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert result.returncode == 0, result.stderr


def test_empty_final_page_updates_bottom_without_another_scroll():
    node = shutil.which("node")
    assert node
    root = Path(__file__).resolve().parents[2]
    script = r'''
const fs=require('fs');
let source=fs.readFileSync('tests/unit/photo_timeline_context_probe.js','utf8').split('const host=new Element("div"),mount=')[0];
source += `
let synced=[];window.PhotoDateNavigation={atScrollEnd:s=>s.scrollHeight-s.clientHeight-s.scrollTop<=1,
 mount:()=>({update(){},sync:(date,pos)=>synced.push(pos),dispose(){}})};
document.querySelector=()=>null;document.scrollingElement={scrollHeight:2000,clientHeight:800,scrollTop:1200};
const host=new Element('div');rectPositions={1:100,2:220,3:340};
const rows=Array.from({length:3},(_,i)=>({asset_id:i+1,anchor:'a'+(i+1),group_key:'2024-01-01',date_state:'trusted',display_time:{value:'2024-01-01'}}));
const mount=window.PhotoTimeline.mount({host,deferInitialLoad:true,scope:{kind:'all'},adapter:{positionNavigation:true,
 fetchPage:async p=>p.navigation_range?{earliest:'2024-01-01',latest:'2024-01-01',position_total:3,position_revision:'v',position_months:[{month:'2024-01',count:3}],catalog_filter_revision:1,read_version:'r'}:
 p.cursor?{assets:[],next_cursor:null,catalog_filter_revision:1,read_version:'r'}:{assets:rows,next_cursor:'tail',catalog_filter_revision:1,read_version:'r'},
 renderAsset:item=>{const card=new Element('button');card.className='photo-timeline__card';return card;}}});
(async()=>{await mount.setScope({kind:'all'});for(let i=0;i<10;i++)await Promise.resolve();
 events.scroll();assert.equal(synced.at(-1),0,'pending continuation must not claim the end');
 await mount.append();assert.equal(synced.at(-1),2,'empty final page must update without a new scroll');
 mount.dispose();})().catch(e=>{console.error(e);process.exitCode=1});`;
new Function('require','process','console','AbortController','setTimeout','clearTimeout',source)(require,process,console,AbortController,setTimeout,clearTimeout);
'''
    result = subprocess.run([node, "-e", script], cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert result.returncode == 0, result.stderr


def test_shared_grid_flattens_only_the_timeline_batches():
    web = Path(__file__).resolve().parents[2] / "src/photo_search/web"
    css = " ".join((web / "photo-timeline.css").read_text(encoding="utf-8").split())
    assert ".photo-timeline__groups:not([hidden]), .photo-timeline__page { display: grid;" in css
    assert ".photo-timeline__groups > .photo-timeline__page { display: contents; }" in css
    assert ".photo-timeline__groups:not([hidden]), .photo-timeline__page { grid-template-columns: repeat(2," in css
    for role in ("heading", "spacer"):
        assert f".photo-timeline__{role} {{ grid-column: 1 / -1;" in css
    people = (web / "persons.css").read_text(encoding="utf-8")
    assert ".pa-timeline .photo-timeline__groups, .pa-timeline .photo-timeline__page" in people
