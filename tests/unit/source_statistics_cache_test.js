const fs = require('fs'), assert = require('assert/strict');
const app = fs.readFileSync('src/photo_search/web/app.js', 'utf8');
const html = fs.readFileSync('src/photo_search/web/index.html', 'utf8');
assert.doesNotMatch(app, /aisearch\.source-statistics\.v1|SourceStatisticsCache|crypto\.subtle/);
assert.doesNotMatch(html, /source-statistics-cache\.js/);
assert.match(app, /request\("\/source-statistics"\)/);
