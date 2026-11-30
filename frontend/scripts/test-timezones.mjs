// Run the frontend test suite once per timezone (npm run test:timezones).
//
// Server timestamps are UTC and are shown in the viewer's timezone, so the
// same tests must pass whatever zone the browser is in. TZ is set when each
// test process starts (changing it inside a running process is not
// reliable). Works on Windows, macOS and Linux.
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const ZONES = ["UTC", "Asia/Kolkata", "America/New_York"];
const vitest = fileURLToPath(new URL("../node_modules/vitest/vitest.mjs", import.meta.url));
const failed = [];

for (const zone of ZONES) {
  console.log(`\n=== TZ=${zone} ===`);
  const run = spawnSync(process.execPath, [vitest, "run"], {
    stdio: "inherit",
    env: { ...process.env, TZ: zone },
  });
  if (run.status !== 0) failed.push(zone);
}

if (failed.length > 0) {
  console.error(`\nFrontend tests failed in: ${failed.join(", ")}`);
  process.exit(1);
}
console.log(`\nFrontend tests passed in: ${ZONES.join(", ")}`);
