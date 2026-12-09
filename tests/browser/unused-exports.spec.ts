import {test, expect} from '@playwright/test';
import {readdirSync} from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import ts from 'typescript';

// tsc's noUnusedLocals finds what a module keeps to itself; this finds an export that nothing refers to,
// in the app or in these specs (#444).
test('every export in frontend/src is used', () => {
  const root = fileURLToPath(new URL('../../', import.meta.url)),
    source = path.join(root, 'frontend/src/');
  const config = ts.getParsedCommandLineOfConfigFile(
    path.join(root, 'tsconfig.json'),
    {},
    {...ts.sys, onUnRecoverableConfigFileDiagnostic: () => {}}
  )!;
  const specs = readdirSync(path.join(root, 'tests/browser'))
    .filter(name => name.endsWith('.ts'))
    .map(name => path.join(root, 'tests/browser', name));
  const program = ts.createProgram({rootNames: [...config.fileNames, ...specs], options: config.options}),
    checker = program.getTypeChecker();
  const files = program
    .getSourceFiles()
    .filter(file => file.fileName.startsWith(source) || specs.includes(file.fileName));
  const target = (symbol?: ts.Symbol) =>
    symbol && symbol.flags & ts.SymbolFlags.Alias ? checker.getAliasedSymbol(symbol) : symbol;
  const used = new Set<ts.Declaration>();
  const mark = (symbol: ts.Symbol | undefined, name: ts.Node) => {
    for (const declaration of target(symbol)?.declarations ?? [])
      if ((declaration as ts.NamedDeclaration).name !== name) used.add(declaration);
  };
  const visit = (node: ts.Node): void => {
    // A plain `export {name}` refers to the name without using it.
    if (ts.isIdentifier(node) && !ts.isExportSpecifier(node.parent))
      mark(checker.getSymbolAtLocation(node), node);
    if (ts.isShorthandPropertyAssignment(node))
      mark(checker.getShorthandAssignmentValueSymbol(node), node.name);
    // `const {name} = await import('./module')`
    if (ts.isBindingElement(node) && ts.isObjectBindingPattern(node.parent)) {
      const name = node.propertyName ?? node.name;
      if (ts.isIdentifier(name)) mark(checker.getTypeAtLocation(node.parent).getProperty(name.text), name);
    }
    ts.forEachChild(node, visit);
  };
  files.forEach(visit);
  const unused = files
    .filter(file => file.fileName.startsWith(source))
    .flatMap(file => {
      const module = checker.getSymbolAtLocation(file);
      const exports = module ? checker.getExportsOfModule(module) : [];
      return exports
        .filter(symbol => !target(symbol)?.declarations?.some(declaration => used.has(declaration)))
        .map(symbol => `${path.relative(root, file.fileName)}: ${symbol.name}`);
    });
  expect(files.length).toBeGreaterThan(90);
  expect(unused).toEqual([]);
});
