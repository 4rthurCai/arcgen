// Mask data, not executable expressions, for the existing interop policy.
const fs = require('node:fs');
const ts = require(require.resolve('typescript', {paths: [process.cwd()]}));
const {code, file} = JSON.parse(fs.readFileSync(0, 'utf8'));
const source = ts.createSourceFile(file, code, ts.ScriptTarget.Latest, true);
if (source.parseDiagnostics.length) {
  process.stdout.write('null'); return;
}
const ranges = [];
function visit(node) {
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)
      || ts.isRegularExpressionLiteral(node) || ts.isJsxText(node)
      || [ts.SyntaxKind.TemplateHead, ts.SyntaxKind.TemplateMiddle, ts.SyntaxKind.TemplateTail].includes(node.kind)) {
    ranges.push([node.getStart(source), node.end]);
    return;
  }
  ts.forEachChild(node, visit);
}
function mask(text, spans) {
  for (const [start, end] of spans.sort((a, b) => b[0] - a[0]))
    text = text.slice(0, start) + text.slice(start, end).replace(/[^\r\n]/g, ' ') + text.slice(end);
  return text;
}
visit(source);
let result = mask(code, ranges);
// Once literal ranges are blank, comment-looking text inside JSX, templates and
// regular expressions cannot consume real code. Leave interpolation code intact.
const scanner = ts.createScanner(ts.ScriptTarget.Latest, false, ts.LanguageVariant.Standard, result);
const comments = [];
for (let token = scanner.scan(); token !== ts.SyntaxKind.EndOfFileToken; token = scanner.scan())
  if (token === ts.SyntaxKind.SingleLineCommentTrivia || token === ts.SyntaxKind.MultiLineCommentTrivia)
    comments.push([scanner.getTokenPos(), scanner.getTextPos()]);
result = mask(result, comments);
process.stdout.write(JSON.stringify(result));
