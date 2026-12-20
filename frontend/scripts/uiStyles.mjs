import { readFileSync } from "node:fs";

export function stylesheetHrefs(html) {
  return (html.match(/<link\b[^>]*>/gi) ?? [])
    .filter((tag) => /\brel=["']stylesheet["']/i.test(tag))
    .map((tag) => {
      const href = tag.match(/\bhref=["']([^"']+)["']/i)?.[1];
      if (!href?.startsWith("/_next/static/")) throw new Error("Unexpected stylesheet in built page.");
      return href;
    });
}

export function pageStyles(page) {
  const html = readFileSync(new URL(`../.next/server/app/${page}.html`, import.meta.url), "utf8");
  const hrefs = stylesheetHrefs(html);
  if (!hrefs.length) throw new Error("Build the frontend before rendering UI samples.");
  return hrefs.map((href) => readFileSync(new URL(`../.next/${href.slice("/_next/".length)}`, import.meta.url), "utf8")).join("\n");
}
