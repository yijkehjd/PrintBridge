# -*- coding: utf-8 -*-
"""内置网页测试页（单文件 HTML，无外部 CDN 依赖）。"""

INDEX_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PrintBridge 打印助手 · 测试页</title>
<style>
  :root { --blue:#1f6feb; --blue-dark:#1558c0; --bg:#f3f6fb; --card:#ffffff; --text:#1f2937; --muted:#6b7280; --line:#e5e7eb; --ok:#15803d; --bad:#b91c1c; --warn:#b45309; }
  * { box-sizing:border-box; }
  body { margin:0; background:linear-gradient(160deg,#eef4ff 0%,#f7f9fc 55%,#f3f6fb 100%); font-family:"Microsoft YaHei","PingFang SC",system-ui,sans-serif; color:var(--text); }
  .wrap { max-width:980px; margin:0 auto; padding:28px 18px 56px; }
  header { display:flex; align-items:center; justify-content:space-between; gap:16px; flex-wrap:wrap; margin-bottom:18px; }
  h1 { font-size:26px; margin:0; letter-spacing:.5px; }
  h1 small { font-weight:400; color:var(--muted); font-size:14px; margin-left:8px; }
  .pill { display:inline-flex; align-items:center; gap:6px; padding:6px 12px; border-radius:999px; background:#e8f7ee; color:var(--ok); font-size:13px; font-weight:600; }
  .pill.bad { background:#fdecec; color:var(--bad); }
  .dot { width:8px; height:8px; border-radius:50%; background:currentColor; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:14px; padding:20px; margin-bottom:16px; box-shadow:0 8px 24px rgba(31,111,235,.06); }
  .card h2 { margin:0 0 14px; font-size:17px; display:flex; align-items:center; gap:8px; }
  .num { width:24px; height:24px; border-radius:50%; background:var(--blue); color:#fff; font-size:13px; display:inline-flex; align-items:center; justify-content:center; flex:0 0 auto; }
  .row { display:flex; gap:10px; flex-wrap:wrap; align-items:center; }
  input[type=text], select { border:1px solid #cfd8e3; border-radius:9px; padding:10px 12px; font-size:15px; outline:none; background:#fff; color:var(--text); }
  input[type=text]:focus, select:focus { border-color:var(--blue); box-shadow:0 0 0 3px rgba(31,111,235,.12); }
  .code { width:170px; letter-spacing:8px; font-size:22px; text-align:center; font-weight:700; }
  button { border:0; border-radius:9px; padding:10px 18px; font-size:15px; cursor:pointer; background:var(--blue); color:#fff; font-weight:600; transition:.15s; }
  button:hover { background:var(--blue-dark); }
  button:disabled { opacity:.5; cursor:not-allowed; }
  button.ghost { background:#eef3fb; color:#1f4f9e; }
  button.ghost:hover { background:#e0eaf9; }
  .muted { color:var(--muted); font-size:13px; line-height:1.7; }
  .msg { margin-top:12px; padding:10px 12px; border-radius:9px; font-size:14px; display:none; white-space:pre-wrap; word-break:break-word; }
  .msg.show { display:block; }
  .msg.ok { background:#ecfdf3; color:var(--ok); border:1px solid #bbf7d0; }
  .msg.bad { background:#fef2f2; color:var(--bad); border:1px solid #fecaca; }
  .msg.info { background:#eff6ff; color:#1e40af; border:1px solid #bfdbfe; }
  .filebox { border:1.5px dashed #b9c8dc; border-radius:11px; padding:18px; text-align:center; background:#fafcff; }
  .filebox input { max-width:100%; }
  .grid { display:grid; grid-template-columns:1fr 130px auto; gap:10px; align-items:center; margin-top:14px; }
  .progress { height:8px; background:#e8eef8; border-radius:99px; overflow:hidden; margin-top:12px; display:none; }
  .progress.show { display:block; }
  .progress > div { height:100%; width:0; background:linear-gradient(90deg,#3b82f6,#1f6feb); transition:width .12s; }
  table { width:100%; border-collapse:collapse; font-size:13.5px; }
  th, td { text-align:left; padding:9px 8px; border-bottom:1px solid var(--line); vertical-align:top; word-break:break-word; }
  th { color:var(--muted); font-weight:600; background:#fafbfe; }
  .tag { display:inline-block; padding:2px 8px; border-radius:99px; font-size:12px; font-weight:600; }
  .tag.ok { background:#e8f7ee; color:var(--ok); }
  .tag.bad { background:#fdecec; color:var(--bad); }
  .empty { text-align:center; color:var(--muted); padding:20px 0; }
  footer { text-align:center; color:var(--muted); font-size:12.5px; margin-top:22px; line-height:1.8; }
  @media (max-width:640px) { .grid { grid-template-columns:1fr; } .code { width:100%; } }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>PrintBridge 打印助手 <small>网页测试页</small></h1>
      <div class="muted" style="margin-top:6px">局域网直连 · 不需要外网 · 不需要账号</div>
    </div>
    <span id="svcPill" class="pill bad"><span class="dot"></span><span id="svcText">正在连接电脑端服务…</span></span>
  </header>

  <div class="card">
    <h2><span class="num">1</span>配对电脑端</h2>
    <div class="row">
      <input id="code" class="code" type="text" inputmode="numeric" maxlength="6" placeholder="6 位配对码" autocomplete="off">
      <button id="pairBtn">配对</button>
      <span class="muted">配对码显示在电脑端 PrintBridge 窗口里。配对成功后本次浏览器会话免再输入。</span>
    </div>
    <div id="pairMsg" class="msg"></div>
  </div>

  <div class="card">
    <h2><span class="num">2</span>选择打印机与文件</h2>
    <div class="row">
      <label for="printer" class="muted">打印机</label>
      <select id="printer" style="min-width:240px" disabled><option value="">请先配对</option></select>
      <button id="refreshPrinters" class="ghost" disabled>刷新打印机</button>
      <label for="copies" class="muted" style="margin-left:8px">份数</label>
      <select id="copies">
        <option>1</option><option>2</option><option>3</option><option>4</option><option>5</option>
        <option>6</option><option>7</option><option>8</option><option>9</option>
      </select>
    </div>
    <div class="filebox" style="margin-top:14px">
      <input id="file" type="file" accept=".pdf,.jpg,.jpeg,.png,.bmp,.webp,.doc,.docx,.xls,.xlsx,.txt">
      <div class="muted" style="margin-top:8px">支持 PDF、JPG/PNG/BMP/WEBP、DOC/DOCX、XLS/XLSX、TXT，单文件最大 100MB。份数、纸张、双面沿用打印机默认设置。</div>
    </div>
    <div class="progress" id="progress"><div id="progressBar"></div></div>
    <div class="row" style="margin-top:14px">
      <button id="printBtn" disabled>开始打印</button>
      <span id="uploadText" class="muted"></span>
    </div>
    <div id="printMsg" class="msg"></div>
  </div>

  <div class="card">
    <h2><span class="num">3</span>最近打印记录 <button id="refreshJobs" class="ghost" style="margin-left:auto;padding:6px 12px;font-size:13px" disabled>刷新</button></h2>
    <div style="overflow-x:auto">
      <table>
        <thead><tr><th style="width:150px">时间</th><th>文件名</th><th>打印机</th><th style="width:52px">份数</th><th>结果</th></tr></thead>
        <tbody id="jobsBody"><tr><td colspan="5" class="empty">配对后显示最近 20 条任务记录</td></tr></tbody>
      </table>
    </div>
  </div>

  <footer>
    PrintBridge 电脑端测试页 · 服务只监听局域网，所有数据保存在电脑本地<br>
    手机请安装 PrintBridge.apk（打印助手），在同一 WiFi 下自动发现本机或手动填写电脑 IP 与端口。
  </footer>
</div>

<script>
(function () {
  "use strict";
  var token = sessionStorage.getItem("pb_token") || "";
  var $ = function (id) { return document.getElementById(id); };
  var state = { printers: [], defaultPrinter: "", busy: false };

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];
    });
  }
  function showMsg(el, text, type) {
    el.textContent = text || "";
    el.className = "msg" + (text ? " show " + (type || "info") : "");
  }
  function setBusy(b) {
    state.busy = b;
    $("printBtn").disabled = b || !$("file").files.length || !token;
    $("pairBtn").disabled = b;
  }
  function api(path, options) {
    options = options || {};
    var headers = options.headers || {};
    if (token) headers["X-Token"] = token;
    var opts = { method: options.method || "GET", headers: headers, cache: "no-store" };
    if (options.body !== undefined) opts.body = options.body;
    return fetch(path, opts).then(function (res) {
      return res.text().then(function (txt) {
        var data;
        try { data = JSON.parse(txt); } catch (e) { data = { ok: false, error: "服务返回了无法解析的内容（HTTP " + res.status + "）" }; }
        if (!res.ok || data.ok === false) {
          var err = new Error(data.error || ("请求失败（HTTP " + res.status + "）"));
          err.status = res.status;
          throw err;
        }
        return data;
      });
    }, function () {
      var err = new Error("无法连接电脑端服务，请确认 PrintBridge 正在运行。");
      err.status = 0;
      throw err;
    });
  }

  function refreshPing() {
    fetch("/api/ping", { cache: "no-store" }).then(function (r) { return r.json(); }).then(function (d) {
      $("svcPill").className = "pill";
      $("svcText").textContent = "服务运行中 · " + d.name + " · v" + d.version;
    }).catch(function () {
      $("svcPill").className = "pill bad";
      $("svcText").textContent = "电脑端服务未响应";
    });
  }

  function enablePairedUi() {
    $("refreshPrinters").disabled = false;
    $("refreshJobs").disabled = false;
    $("printer").disabled = false;
    $("printBtn").disabled = state.busy || !$("file").files.length || !token;
  }

  function loadPrinters() {
    if (!token) return Promise.resolve();
    $("printer").disabled = true;
    return api("/api/printers").then(function (data) {
      state.printers = data.printers || [];
      state.defaultPrinter = data.default_printer || "";
      var sel = $("printer");
      sel.innerHTML = "";
      if (!state.printers.length) {
        var o = document.createElement("option");
        o.value = ""; o.textContent = "电脑端未检测到已安装的打印机";
        sel.appendChild(o);
      } else {
        state.printers.forEach(function (p) {
          var opt = document.createElement("option");
          opt.value = p.name;
          opt.textContent = p.name + (p.default ? "（默认）" : "") + " · " + p.status;
          sel.appendChild(opt);
        });
        var chosen = state.printers.some(function (p) { return p.name === state.defaultPrinter; }) ? state.defaultPrinter : state.printers[0].name;
        sel.value = chosen;
      }
      sel.disabled = false;
      enablePairedUi();
      showMsg($("pairMsg"), "配对成功，已读取 " + state.printers.length + " 台打印机。", "ok");
    }).catch(function (err) {
      if (err.status === 401) {
        token = ""; sessionStorage.removeItem("pb_token");
        $("svcText").textContent = "配对已失效，请重新输入配对码";
        $("pairMsg").textContent = err.message;
        showMsg($("pairMsg"), err.message, "bad");
      } else {
        showMsg($("pairMsg"), err.message, "bad");
      }
      $("printer").disabled = false;
    });
  }

  function loadJobs() {
    if (!token) return Promise.resolve();
    return api("/api/jobs").then(function (data) {
      var jobs = data.jobs || [];
      var body = $("jobsBody");
      if (!jobs.length) {
        body.innerHTML = '<tr><td colspan="5" class="empty">暂无打印记录</td></tr>';
        return;
      }
      body.innerHTML = jobs.map(function (j) {
        return "<tr><td>" + esc(j.time) + "</td><td>" + esc(j.filename) + "</td><td>" + esc(j.printer) + "</td><td>" + esc(j.copies) + "</td><td>" +
          '<span class="tag ' + (j.ok ? "ok" : "bad") + '">' + (j.ok ? "成功" : "失败") + "</span> " + esc(j.result) + "</td></tr>";
      }).join("");
    }).catch(function (err) {
      $("jobsBody").innerHTML = '<tr><td colspan="5" class="empty">' + esc(err.message) + "</td></tr>";
    });
  }

  $("pairBtn").addEventListener("click", function () {
    var code = $("code").value.trim();
    if (!/^\d{6}$/.test(code)) { showMsg($("pairMsg"), "请输入电脑端显示的 6 位数字配对码。", "bad"); return; }
    $("pairBtn").disabled = true;
    showMsg($("pairMsg"), "正在配对…", "info");
    api("/api/pair", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: code, device: "网页测试页" })
    }).then(function (data) {
      token = data.token;
      sessionStorage.setItem("pb_token", token);
      $("code").value = "";
      showMsg($("pairMsg"), "配对成功，正在读取打印机列表…", "ok");
      return loadPrinters().then(loadJobs);
    }).catch(function (err) {
      showMsg($("pairMsg"), err.message, "bad");
    }).finally(function () { $("pairBtn").disabled = false; });
  });

  $("refreshPrinters").addEventListener("click", function () { loadPrinters(); });
  $("refreshJobs").addEventListener("click", function () { loadJobs(); });

  $("file").addEventListener("change", function () {
    var f = $("file").files[0];
    $("uploadText").textContent = f ? ("已选择：" + f.name + "（" + (f.size / 1024 / 1024).toFixed(2) + " MB）") : "";
    $("printBtn").disabled = state.busy || !f || !token;
    showMsg($("printMsg"), "", "info");
    $("progress").className = "progress";
  });

  $("printBtn").addEventListener("click", function () {
    var f = $("file").files[0];
    if (!f) { showMsg($("printMsg"), "请先选择文件。", "bad"); return; }
    if (!token) { showMsg($("printMsg"), "请先输入配对码完成配对。", "bad"); return; }
    if (f.size > 100 * 1024 * 1024) {
      showMsg($("printMsg"), "文件过大：" + f.name + " 大小为 " + (f.size / 1024 / 1024).toFixed(1) + " MB，超过 100MB 限制。", "bad");
      return;
    }
    var printer = $("printer").value || "";
    var copies = $("copies").value || "1";
    setBusy(true);
    showMsg($("printMsg"), "正在上传并提交打印…", "info");
    $("progress").className = "progress show";
    $("progressBar").style.width = "0%";

    var xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/print", true);
    xhr.setRequestHeader("X-Token", token);
    xhr.setRequestHeader("X-File-Name", encodeURIComponent(f.name));
    xhr.setRequestHeader("X-Printer", encodeURIComponent(printer));
    xhr.setRequestHeader("X-Copies", copies);
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.upload.onprogress = function (ev) {
      if (ev.lengthComputable) {
        var pct = Math.round(ev.loaded / ev.total * 100);
        $("progressBar").style.width = pct + "%";
        $("uploadText").textContent = "上传进度 " + pct + "%（" + (ev.loaded / 1024 / 1024).toFixed(2) + " / " + (ev.total / 1024 / 1024).toFixed(2) + " MB）";
      }
    };
    xhr.onload = function () {
      setBusy(false);
      var data;
      try { data = JSON.parse(xhr.responseText); } catch (e) { data = { ok: false, error: "服务返回了无法解析的内容（HTTP " + xhr.status + "）" }; }
      if (xhr.status >= 200 && xhr.status < 300 && data.ok !== false) {
        $("progressBar").style.width = "100%";
        showMsg($("printMsg"), "打印成功：" + (data.message || "已提交打印队列") + "\n文件：" + data.filename + "　打印机：" + data.printer + "　份数：" + data.copies, "ok");
        loadJobs();
      } else {
        showMsg($("printMsg"), "打印失败：" + (data.error || ("HTTP " + xhr.status)), "bad");
        if (xhr.status === 401) {
          token = ""; sessionStorage.removeItem("pb_token");
          showMsg($("printMsg"), "配对已失效，请重新输入电脑端当前显示的 6 位配对码后再试。", "bad");
        }
        loadJobs();
      }
    };
    xhr.onerror = function () {
      setBusy(false);
      showMsg($("printMsg"), "连接失败：上传过程中无法连接电脑端服务，请检查电脑端是否仍在运行、WiFi 是否断开。", "bad");
    };
    xhr.send(f);
  });

  refreshPing();
  if (token) {
    loadPrinters().then(loadJobs).catch(function () {});
  }
  setInterval(refreshPing, 10000);
})();
</script>
</body>
</html>
"""
