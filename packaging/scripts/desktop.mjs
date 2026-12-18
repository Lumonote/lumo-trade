import { execFileSync } from "node:child_process";
import { run } from "@tauri-apps/cli";

const release = /^[vV]?(\d+\.\d+\.\d+)$/;

function git(...args) {
  try {
    return execFileSync("git", args, { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).trim();
  } catch {
    return "";
  }
}

// CI 的标签优先。本地构建只认当前提交的标签或版本分支，避免误用旧标签。
const configured = process.env.KRONOS_RELEASE_VERSION?.trim();
if (configured && !release.test(configured)) {
  throw new Error("KRONOS_RELEASE_VERSION 必须是 v主.次.修订 格式的发布标签");
}
const source = configured || git("tag", "--points-at", "HEAD", "--sort=-v:refname")
  .split(/\r?\n/).find(tag => release.test(tag)) || git("branch", "--show-current");
const version = release.exec(source)?.[1];
const [command, ...args] = process.argv.slice(2);
process.env.KRONOS_RELEASE_VERSION = version ? `v${version}` : "";

// Tauri CLI 要求显式版本。普通开发分支沿用 Cargo 为未发布项目生成的默认值，
// 仅用于打包，不能作为正式标签参与更新比较。
const bundleVersion = version || JSON.parse(execFileSync("cargo", [
  "metadata", "--no-deps", "--format-version=1", "--manifest-path", "src-tauri/Cargo.toml",
], { encoding: "utf8" })).packages[0].version;
await run([command, "--config", JSON.stringify({ version: bundleVersion }), ...args], `npm run desktop:${command}`);
