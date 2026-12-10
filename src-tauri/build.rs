use std::path::Path;
use std::process::Command;

fn git_release_version() -> Option<String> {
    let project_root = Path::new(env!("CARGO_MANIFEST_DIR")).parent()?;
    for args in [
        ["describe", "--tags", "--exact-match", "HEAD"].as_slice(),
        ["branch", "--show-current"].as_slice(),
    ] {
        let Ok(output) = Command::new("git")
            .args(args)
            .current_dir(project_root)
            .output()
        else {
            continue;
        };
        if output.status.success() {
            let version = String::from_utf8_lossy(&output.stdout).trim().to_string();
            if !version.is_empty() {
                return Some(version);
            }
        }
    }
    None
}

fn main() {
    println!("cargo:rerun-if-env-changed=KRONOS_BACKEND_BUNDLE_MODE");
    println!("cargo:rerun-if-env-changed=KRONOS_WEB_SERVER");
    println!("cargo:rerun-if-env-changed=KRONOS_RELEASE_VERSION");
    let bundle_mode =
        std::env::var("KRONOS_BACKEND_BUNDLE_MODE").unwrap_or_else(|_| "lite".to_string());
    let web_server = std::env::var("KRONOS_WEB_SERVER").unwrap_or_else(|_| "robyn".to_string());
    let release_version = std::env::var("KRONOS_RELEASE_VERSION")
        .ok()
        .filter(|version| !version.trim().is_empty())
        .or_else(git_release_version)
        .unwrap_or_default();
    println!("cargo:rustc-env=KRONOS_BACKEND_BUNDLE_MODE={bundle_mode}");
    println!("cargo:rustc-env=KRONOS_WEB_SERVER={web_server}");
    println!("cargo:rustc-env=KRONOS_RELEASE_VERSION={release_version}");
    tauri_build::build()
}
