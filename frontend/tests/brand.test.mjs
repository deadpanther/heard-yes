import assert from "node:assert/strict";
import { test } from "node:test";
import { brandFor } from "../src/lib/brand.ts";
import { readFileSync } from "node:fs";

test("the clinic is the default caller-page brand", () => {
  assert.equal(brandFor(undefined).title, "Meridian Health – Virtual Front Desk");
  assert.deepEqual(brandFor("unknown"), brandFor("clinic"));
});

test("every installed profile has matching non-clinical caller branding", () => {
  const source = readFileSync(new URL("../../backend/app/profile_ids.py", import.meta.url), "utf8");
  const profiles = [...source.matchAll(/= '([a-z]+)'/g)].map((match) => match[1]);
  assert.deepEqual(profiles, ["clinic", "salon", "restaurant", "bar", "school", "university"]);
  for (const profile of profiles.filter((value) => value !== "clinic")) {
    const brand = brandFor(profile);
    assert.equal(brand.clinical, false);
    assert.doesNotMatch(Object.values(brand).join(" "), /\b(clinics?|patients?|doctors?|Meridian|HEALTH)\b/i);
    assert.notEqual(brand.title, brandFor("clinic").title);
  }
});

test("the salon page carries no clinic wording", () => {
  const text = Object.values(brandFor("salon")).join(" ");
  assert.match(text, /Lumen Salon/);
  assert.doesNotMatch(text, /\b(clinics?|patients?|doctors?|Meridian|HEALTH)\b/i);
});
