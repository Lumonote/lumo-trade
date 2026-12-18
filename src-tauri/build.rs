fn main() {
    println!("cargo:rerun-if-env-changed=KRONOS_BACKEND_BUNDLE_MODE");
    println!("cargo:rerun-if-env-changed=KRONOS_WEB_SERVER");
    println!("cargo:rerun-if-env-changed=KRONOS_RELEASE_VERSION");
    let bundle_mode =
        std::env::var("KRONOS_BACKEND_BUNDLE_MODE").unwrap_or_else(|_| "lite".to_string());
    let web_server = std::env::var("KRONOS_WEB_SERVER").unwrap_or_else(|_| "robyn".to_string());
    let release_version = std::env::var("KRONOS_RELEASE_VERSION").unwrap_or_default();
    println!("cargo:rustc-env=KRONOS_BACKEND_BUNDLE_MODE={bundle_mode}");
    println!("cargo:rustc-env=KRONOS_WEB_SERVER={web_server}");
    println!("cargo:rustc-env=KRONOS_RELEASE_VERSION={release_version}");
    tauri_build::build()
}
