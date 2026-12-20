/** Match the project's modern TS target, including native Error subclass semantics, in DOM/SSR checks. */
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';

export function bookingSettingsUi() {
  const cache = new Map();
  function load(id, parent = import.meta.url) {
    if (!id.startsWith('@/')) return createRequire(parent)(id);
    const file = new URL(`../src/${id.slice(2)}${id === '@/components/BookingSettings' ? '.tsx' : '.ts'}`, import.meta.url);
    if (cache.has(file.href)) return cache.get(file.href).exports;
    const loadedModule = { exports: {} };
    cache.set(file.href, loadedModule);
    const output = ts.transpileModule(readFileSync(file, 'utf8'), {
      fileName: fileURLToPath(file), compilerOptions: { target: ts.ScriptTarget.ES2017, jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS },
    }).outputText;
    new Function('require', 'module', 'exports', output)((next) => load(next, file.href), loadedModule, loadedModule.exports);
    return loadedModule.exports;
  }
  return load('@/components/BookingSettings');
}
