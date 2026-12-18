// Local CSV import parser: no network or browser required.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const src = fs.readFileSync(path.join(__dirname, 'admin', 'fleet.js'), 'utf8');
const begin = src.indexOf('function parseResearchCsv(');
const end = src.indexOf('function mountLocalResearch(', begin);
assert.ok(begin >= 0 && end > begin, 'CSV parser must be present');
const context = vm.createContext({});
vm.runInContext(src.slice(begin, end), context);
const parse = text => JSON.parse(JSON.stringify(context.parseResearchCsv(text)));
assert.deepEqual(parse('name,value\r\n"north, plot",42\r\n'), [['name','value'],['north, plot','42']]);
assert.deepEqual(parse('a,b\n"one\ntwo","x""y"'), [['a','b'],['one\ntwo','x"y']]);
assert.throws(() => parse('a,b\n"unterminated,1'), /Unclosed/);
assert.throws(() => parse('a,b\nonly-one'), /column count/);
assert.throws(() => parse('a\n"x"oops'), /Malformed/);
assert.throws(() => parse('a\n' + '1\n'.repeat(50001)), /50,000/);
console.log('Research CSV parser tests passed');
