// SheeshifyClipz desktop shell: starts the local Python engine and shows the UI in a native window.
const { app, BrowserWindow, shell, dialog, ipcMain, Menu } = require("electron");
const { spawn, execFile } = require("child_process");
const path = require("path");
const fs = require("fs");
const http = require("http");
const net = require("net");

const ROOT = path.resolve(__dirname, "..");
const PY = path.join(ROOT, ".venv", "Scripts", "python.exe");
let backend = null;
let port = 7420;
let win = null;
let quitting = false;

const SPLASH = (msg, err) => "data:text/html;charset=utf-8," + encodeURIComponent(`<!doctype html><html><body style="margin:0;height:100vh;display:grid;place-items:center;background:#08080d;color:#ececf5;font-family:Segoe UI,system-ui,sans-serif">
<div style="text-align:center;max-width:560px;padding:20px">
<div style="width:64px;height:64px;margin:0 auto 22px;border-radius:18px;background:linear-gradient(135deg,#7c5cff,#c04dff 50%,#ff4fa3);box-shadow:0 10px 40px rgba(139,107,255,.5);${err ? "" : "animation:p 1.4s infinite ease-in-out"}"></div>
<div style="font-size:22px;font-weight:700;letter-spacing:-.01em">SheeshifyClipz</div>
<div style="margin-top:10px;color:${err ? "#ff5c7a" : "#8c8ca3"};white-space:pre-wrap;line-height:1.5">${msg}</div></div>
<style>@keyframes p{0%,100%{transform:scale(1)}50%{transform:scale(1.12)}}</style></body></html>`);

function freePort(start) {
  return new Promise((resolve) => {
    const s = net.createServer();
    s.once("error", () => resolve(freePort(start + 1)));
    s.listen(start, "127.0.0.1", () => s.close(() => resolve(start)));
  });
}

function waitHealthy(p, timeoutMs) {
  const t0 = Date.now();
  return new Promise((resolve, reject) => {
    const tick = () => {
      const req = http.get({ host: "127.0.0.1", port: p, path: "/api/health", timeout: 1500 }, (res) => {
        res.resume();
        res.statusCode === 200 ? resolve() : retry();
      });
      req.on("error", retry);
      req.on("timeout", () => { req.destroy(); retry(); });
    };
    const retry = () => {
      if (backend && backend.exitCode !== null) return reject(new Error("The engine stopped unexpectedly."));
      if (Date.now() - t0 > timeoutMs) return reject(new Error("The engine took too long to start."));
      setTimeout(tick, 400);
    };
    tick();
  });
}

function startBackend() {
  const env = { ...process.env, SHEESHIFY_HOME: ROOT, PYTHONPATH: path.join(ROOT, "backend"), PYTHONUNBUFFERED: "1", PYTHONUTF8: "1" };
  const logFile = fs.openSync(path.join(ROOT, "data", "engine.log"), "a");
  backend = spawn(PY, ["-m", "sheeshify", "--port", String(port)], { cwd: path.join(ROOT, "backend"), env, windowsHide: true, stdio: ["ignore", logFile, logFile] });
  backend.on("exit", (code) => { if (!quitting && win && !win.isDestroyed()) win.loadURL(SPLASH(`The engine stopped (code ${code}).\nSee data\\engine.log for details, then restart the app.`, true)); });
}

function stopBackend() {
  quitting = true;
  if (backend && backend.exitCode === null) {
    try { execFile("taskkill", ["/pid", String(backend.pid), "/T", "/F"]); } catch { backend.kill(); }
  }
}

async function createWindow() {
  win = new BrowserWindow({
    width: 1480, height: 920, minWidth: 1100, minHeight: 700, backgroundColor: "#08080d", show: false, title: "SheeshifyClipz",
    titleBarStyle: "hidden", titleBarOverlay: { color: "#08080d", symbolColor: "#cfcfe6", height: 40 },
    webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true, nodeIntegration: false, sandbox: true, spellcheck: false },
  });
  win.once("ready-to-show", () => win.show());
  win.loadURL(SPLASH("Starting the engine…"));
  win.webContents.setWindowOpenHandler(({ url }) => { if (/^https?:/i.test(url)) shell.openExternal(url); return { action: "deny" }; });
  win.webContents.on("will-navigate", (e, url) => { if (!url.startsWith(`http://127.0.0.1:${port}`) && !url.startsWith("data:")) { e.preventDefault(); if (/^https?:/i.test(url)) shell.openExternal(url); } });
  win.webContents.on("before-input-event", (e, input) => {
    if (input.type === "keyDown" && input.control && input.shift && input.key.toLowerCase() === "i") win.webContents.toggleDevTools();
    if (input.type === "keyDown" && input.key === "F5") win.webContents.reload();
  });

  if (!fs.existsSync(PY)) {
    win.loadURL(SPLASH("Python environment not found.\nRun setup.bat once in the SheeshifyClipz folder, then start the app again.", true));
    return;
  }
  port = await freePort(7420);
  startBackend();
  try {
    await waitHealthy(port, 90000);
    // the UI is served from this computer: never run a cached copy of an older build
    await win.webContents.session.clearCache().catch(() => {});
    win.loadURL(`http://127.0.0.1:${port}/`);
  } catch (err) {
    win.loadURL(SPLASH(`${err.message}\nSee data\\engine.log for details.`, true));
  }
}

ipcMain.handle("open-path", (_e, p) => shell.openPath(p));
ipcMain.handle("pick-folder", async () => {
  const r = await dialog.showOpenDialog(win, { properties: ["openDirectory", "createDirectory"] });
  return r.canceled ? null : r.filePaths[0];
});

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } });
  app.whenReady().then(() => { Menu.setApplicationMenu(null); createWindow(); });
  app.on("window-all-closed", () => { stopBackend(); app.quit(); });
  app.on("before-quit", stopBackend);
  process.on("exit", stopBackend);
}
