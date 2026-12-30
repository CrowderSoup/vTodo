// The app in a real browser: `npm run browser` runs it in the container that also CI uses, so that a picture taken
// on one machine is the picture on the other. `npm run browser -- --update-snapshots` takes new pictures.
import { defineConfig } from "@playwright/test";

export default defineConfig({
	testDir: ".",
	outputDir: "../../build/browser/results",
	snapshotPathTemplate: "{testDir}/pictures/{arg}{ext}",
	reporter: [["list"], ["html", { outputFolder: "../../build/browser/report", open: "never" }]],
	workers: Number(process.env.BROWSER_WORKERS || 3),
	fullyParallel: true,
	forbidOnly: Boolean(process.env.CI),
	timeout: 60_000,
	expect: { timeout: 10_000, toHaveScreenshot: { maxDiffPixels: 60, threshold: 0.1, animations: "disabled", caret: "hide" } },
	use: {
		actionTimeout: 10_000,
		locale: "en-US",
		timezoneId: "America/Denver",
		contextOptions: { reducedMotion: "reduce" },
		screenshot: "only-on-failure",
		launchOptions: { args: ["--disable-gpu", "--font-render-hinting=none", "--force-color-profile=srgb", "--disable-composited-antialiasing"] },
	},
});
