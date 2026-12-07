// Railway infrastructure for this project (Infrastructure as Code).
// Replaces the old railway.json, which Railway stopped reading on 2027-01-01.
//
//   railway config plan     preview what would change on Railway (read-only)
//   railway config apply    make Railway match this file
//
// Needs Node 22+ and the SDK: `npm install` in the repo root (package.json).
// Variables are unmanaged: DATABASE_URL etc. are set in Railway, not here.
// See wiki/operations.md, "Railway".
import { defineRailway, github, postgres, project, service, volume } from "railway/iac";

const REGION = "europe-west4-drams3a"; // EU West: everything sits next to the database

export default defineRailway(() => {
  const repo = github("tmikic100/has-web-scraper-novi", { branch: "master", checkSuites: false });

  // Production database. The API reaches it over the private network
  // (postgres.railway.internal); the TCP proxy is the public URL that local
  // tools (pull_production / push_production) use.
  const db = postgres("Postgres", { region: REGION });
  db.deploy = { multiRegionConfig: { [REGION]: { numReplicas: 1 } } };
  db.networking = { privateNetworkEndpoint: "postgres", tcpProxies: { "5432": {} } };
  const dbVolume = volume("postgres-volume", {
    alerts: { usage: { "100": {}, "80": {}, "95": {} } },
    allowOnlineResize: true,
    region: REGION,
    sizeMB: 5000,
  });

  // The API (app/ only): https://has-web-scraper-novi-production.up.railway.app
  const api = service("has-web-scraper-novi", {
    source: repo,
    build: {
      buildEnvironment: "V3",
      builder: "DOCKERFILE",
      dockerfilePath: "Dockerfile",
      watchPatterns: ["app/**", "requirements.txt", "Dockerfile"],
    },
    healthcheck: "/health",
    healthcheckTimeout: 100,
    replicas: { [REGION]: 1 },
    deploy: { limitOverride: { containers: { cpu: 1, memoryBytes: 1000000000 } } },
    cdn: { enabled: true },
  });

  // The weekly update (pipeline/weekly_update.py): runs Monday 05:00 UTC,
  // exits when done, never restarted. Stops early if has.hr hasn't changed.
  const weeklyUpdate = service("weekly-update", {
    source: repo,
    build: {
      buildEnvironment: "V3",
      builder: "DOCKERFILE",
      dockerfilePath: "Dockerfile.pipeline",
      watchPatterns: ["app/**", "pipeline/**", "requirements.txt", "Dockerfile.pipeline"],
    },
    replicas: { [REGION]: 1 },
    deploy: { cronSchedule: "0 5 * * 1", restartPolicyType: "NEVER" },
  });

  return project("graceful-communication", {
    variables: { managed: false },
    resources: [db, api, weeklyUpdate, dbVolume],
  });
});
