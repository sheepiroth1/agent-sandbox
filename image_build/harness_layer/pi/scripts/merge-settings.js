// Merge host preferences into the image's /opt/pi-agent/settings.json.
//
// The image's settings.json is the USER-LEVEL (global) config: it carries the
// "packages" list written by the `pi install` lines in the Containerfile, plus
// any defaults Pi wrote. The host's pi/agent/settings.json holds user
// preferences. The host's "packages" is IGNORED — packages come from the
// Containerfile's `pi install` lines (image.packages). Host values win for
// everything else; the "packages" array is kept from the image.
//
// Per-project overrides are NOT handled here: at run time, Pi reads
// <cwd>/.pi/settings.json (mounted from project_mounts/<id>/<harness>/.pi) and
// overrides this user-level file with it. This script only sets the baseline.
const fs = require("fs");
const file = "/opt/pi-agent/settings.json";
const image = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, "utf8")) : {};
const host  = JSON.parse(fs.readFileSync("/tmp/host-settings.json", "utf8"));
const { packages: _ignored, ...hostRest } = host;  // drop host's packages
fs.writeFileSync(file, JSON.stringify({ ...image, ...hostRest, packages: image.packages || [] }, null, 2) + "\n");
