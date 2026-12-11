(function () {
  "use strict";

  var blobUrls = new Map();
  var createObjectURL = URL.createObjectURL.bind(URL);
  var revokeObjectURL = URL.revokeObjectURL.bind(URL);
  var anchorClick = HTMLAnchorElement.prototype.click;

  URL.createObjectURL = function (blob) {
    var url = createObjectURL(blob);
    if (blob instanceof Blob) blobUrls.set(url, blob);
    return url;
  };

  URL.revokeObjectURL = function (url) {
    blobUrls.delete(url);
    revokeObjectURL(url);
  };

  function nativeInvoke() {
    if (document.body.dataset.desktopMode !== "1") return null;
    var bridge = window.__TAURI__;
    return bridge && bridge.core && typeof bridge.core.invoke === "function"
      ? bridge.core.invoke.bind(bridge.core)
      : null;
  }

  function notify(message) {
    if (typeof window.showToast === "function") {
      window.showToast(message);
      return;
    }
    var toast = document.getElementById("lumoDownloadStatus");
    if (!toast) {
      toast = document.createElement("div");
      toast.id = "lumoDownloadStatus";
      toast.setAttribute("role", "status");
      Object.assign(toast.style, {
        position: "fixed",
        zIndex: "1400",
        right: "20px",
        bottom: "20px",
        maxWidth: "min(420px, calc(100vw - 40px))",
        border: "1px solid rgba(143, 197, 255, .45)",
        borderRadius: "10px",
        padding: "10px 14px",
        color: "#f4f8ff",
        background: "#172548",
        boxShadow: "0 8px 24px rgba(8, 22, 48, .42)",
        font: "13px/1.4 -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif",
      });
      document.body.appendChild(toast);
    }
    toast.textContent = message;
    toast.hidden = false;
    window.clearTimeout(toast.dismissTimer);
    toast.dismissTimer = window.setTimeout(function () { toast.hidden = true; }, 3600);
  }

  function readBase64(blob) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onload = function () {
        var result = String(reader.result || "");
        var separator = result.indexOf(",");
        if (separator < 0) {
          reject(new Error("无法读取导出内容"));
          return;
        }
        resolve(result.slice(separator + 1));
      };
      reader.onerror = function () { reject(reader.error || new Error("无法读取导出内容")); };
      reader.readAsDataURL(blob);
    });
  }

  function saveNative(blob, filename) {
    var invoke = nativeInvoke();
    if (!invoke) return Promise.resolve(false);
    return readBase64(blob).then(function (contentsBase64) {
      return invoke("save_export", { contentsBase64: contentsBase64, filename: filename });
    }).then(function (saved) {
      if (saved) notify("已保存导出文件：" + filename);
      return saved;
    }).catch(function (error) {
      var message = error && error.message ? error.message : String(error);
      notify("导出失败：" + message);
      return false;
    });
  }

  function saveInBrowser(blob, filename) {
    var url = createObjectURL(blob);
    var anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(function () {
      blobUrls.delete(url);
      revokeObjectURL(url);
    }, 1000);
    return Promise.resolve(true);
  }

  function saveAnchor(anchor) {
    var blob = blobUrls.get(anchor.href);
    if (blob) {
      saveNative(blob, anchor.download || "导出文件");
      return;
    }
    fetch(anchor.href, { credentials: "same-origin" })
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.blob();
      })
      .then(function (contents) {
        return saveNative(contents, anchor.download || "导出文件");
      })
      .catch(function (error) {
        var message = error && error.message ? error.message : String(error);
        notify("导出失败：" + message);
      });
  }

  function downloadBlob(blob, filename) {
    if (!(blob instanceof Blob)) return Promise.reject(new Error("导出内容无效"));
    return nativeInvoke() ? saveNative(blob, filename) : saveInBrowser(blob, filename);
  }

  document.addEventListener("click", function (event) {
    if (!nativeInvoke() || !event.target || typeof event.target.closest !== "function") return;
    var anchor = event.target.closest("a[download]");
    if (!anchor || !canSaveAnchor(anchor)) return;
    event.preventDefault();
    event.stopPropagation();
    saveAnchor(anchor);
  }, true);

  window.LumoDownloads = { downloadBlob: downloadBlob };

  HTMLAnchorElement.prototype.click = function () {
    if (nativeInvoke() && this.hasAttribute("download") && canSaveAnchor(this)) {
      saveAnchor(this);
      return;
    }
    return anchorClick.call(this);
  };

  function canSaveAnchor(anchor) {
    if (anchor.href.indexOf("blob:") === 0) return true;
    try {
      return new URL(anchor.href, window.location.href).origin === window.location.origin;
    } catch (_) {
      return false;
    }
  }
})();
