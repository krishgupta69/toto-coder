# TOTO Coder

**Team Of Tiny Offline coders.**

Small AI models on the laptops, phones and PCs you already own, coding together over your Wi-Fi. No cloud. No token bill.

> Releasing soon.

This repo holds the coming-soon page and the build plan for the product.

## The idea

- **Planner:** the biggest model your devices can run splits a request into small jobs and works out which ones depend on each other.
- **Specialists:** small models for HTML, CSS, Python, tests and docs pick up jobs on whichever device is free.
- **Your devices:** your laptop, an old laptop, your phone, a friend's PC on the same Wi-Fi. Every device gets a job.
- **Checks:** tests run on every change, and a PR agent keeps a list of past mistakes so they don't happen again.

Everything runs on your own hardware. Your code never leaves your network.

## The page

One `index.html`, no build step:

- Sanskrit Matrix rain in the background, made from a Hitopadesha verse: *अल्पानामपि वस्तूनां संहतिः कार्यसाधिका*, "even small things, joined together, get the work done."
- A scroll-driven wordmark that opens TOTO into Team Of Tiny Offline coders.
- A simulated run that shows jobs moving between devices.

Fonts load from jsDelivr (Fontsource). Animation uses GSAP, ScrollTrigger and Lenis.

## Run it locally

Open `index.html` in a browser, or serve the folder:

```bash
npx serve .
```

## Deploy

It's a static site, so any static host works: Netlify, Vercel, GitHub Pages, or Render (publish directory `.`, no build command).

## Building it

- `START_HERE.md`: **start here.** One-time setup, daily routine, adding devices, troubleshooting
- `docs/PROMPTS.md`: the exact prompt to paste into Claude Code for each step
- `CLAUDE.md`: rules and stack for the coding agent working on this repo
- `docs/PLAN.md`: the one-week build plan, day by day
- `docs/ARCHITECTURE.md`: how the coordinator, workers and sandbox fit together
- `docs/DECISIONS.md`: every design decision and why

After cloning, run this once so commits keep only your name:

```bash
git config core.hooksPath .githooks
```

