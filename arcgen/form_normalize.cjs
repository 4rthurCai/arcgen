// Use the compiler-owned transform with the application's existing TypeScript parser.
const fs = require('node:fs');
const ts = require(require.resolve('typescript', {paths: [process.cwd()]}));
const normalizeForms = require('./template/frontend/jsx-forms.cjs');
const {code, file} = JSON.parse(fs.readFileSync(0, 'utf8'));
process.stdout.write(JSON.stringify(normalizeForms(ts, code, file)));
