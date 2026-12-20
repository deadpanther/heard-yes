import { existsSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import ts from "typescript";
import { brandFor } from "../src/lib/brand.ts";

// Execute the real UI in Node/React for synthetic render checks; effects and provider I/O do not run.
export function uiFor(profile) {
  const cache = new Map();
  function load(id, parent = import.meta.url) {
    if (id.endsWith('.css')) return {};
    if (id === "@/lib/brand") return { brand: brandFor(profile) };
    if (!id.startsWith("@/") && !id.startsWith(".")) return createRequire(parent)(id);
    const base = id.startsWith("@/") ? new URL(`../src/${id.slice(2)}`, import.meta.url) : new URL(id, parent);
    const file = [base, new URL(base.href + ".tsx"), new URL(base.href + ".ts")]
      .find((candidate) => /\.tsx?$/.test(candidate.pathname) && existsSync(candidate));
    if (!file) throw new Error(`No local UI module: ${id}`);
    if (cache.has(file.href)) return cache.get(file.href).exports;
    const componentModule = { exports: {} };
    cache.set(file.href, componentModule);
    let source = readFileSync(file, "utf8");
    if (file.pathname.endsWith("/WorkflowWorkbench.tsx")) source += "\nexport { TaskSummary, TaskActions, CommunicationDelivery };\n";
    const output = ts.transpileModule(source, { fileName: fileURLToPath(file), compilerOptions: {
      jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS,
    } }).outputText;
    new Function("require", "module", "exports", output)((next) => load(next, file.href), componentModule, componentModule.exports);
    return componentModule.exports;
  }
  return (name) => load(`@/components/${name}`);
}
