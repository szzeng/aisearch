"""Civil range arithmetic stays independent of the browser timezone."""
import json
import os
from pathlib import Path
import subprocess


def test_context_civil_ranges_and_boundaries():
    source = Path('src/photo_search/web/photo-info.js').read_text(encoding='utf-8')
    function = source[source.index('  function contextBounds('):source.index('  function open(assetId, options)')]
    cases = [('2024-02-29T23:45:00.000', '30m'), ('2023-12-31T23:30:00.000', '2h'),
             ('2024-02-29T11:20:00.000', 'day'), ('0001-01-01T00:00:00.000', '30m')]
    program = function + '\nprocess.stdout.write(JSON.stringify(' + json.dumps(cases) + '.map(x=>contextBounds(...x))));'
    env = dict(os.environ, TZ='America/Los_Angeles')
    rows = json.loads(subprocess.run(['node', '-e', program], env=env, check=True, capture_output=True, text=True).stdout)
    assert rows[0] == {'capture_from':'2024-02-29T23:15:00.000', 'capture_to_exclusive':'2024-03-01T00:15:00.000'}
    assert rows[1] == {'capture_from':'2023-12-31T21:30:00.000', 'capture_to_exclusive':'2024-01-01T01:30:00.000'}
    assert rows[2] == {'capture_from':'2024-02-29T00:00:00.000', 'capture_to_exclusive':'2024-03-01T00:00:00.000'}
    assert rows[3]['capture_from'] is None


def test_current_folder_only_preferred_when_valid_for_asset():
    source = Path('src/photo_search/web/photo-info.js').read_text(encoding='utf-8')
    function = source[source.index('  function preferredContextFolder('):source.index('  function open(assetId, options)')]
    program = function + r'''
const folders = [{source_id:1,path:'a'}, {source_id:2,path:'a'}, {source_id:1,path:'ab'}];
const inputs = [{sourceId:2,path:'a'}, {sourceId:1,path:'a'}, {sourceId:1,path:'missing'}, null];
process.stdout.write(JSON.stringify(inputs.map(value=>preferredContextFolder(folders,value))));
'''
    rows = json.loads(subprocess.run(['node', '-e', program], check=True, capture_output=True, text=True).stdout)
    assert rows == [{'source_id':2,'path':'a'}, {'source_id':1,'path':'a'}, None, None]
