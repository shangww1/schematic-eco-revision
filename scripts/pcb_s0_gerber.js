'use strict';
/**
 * S0 探针 8（渲染侧，无 require）：Gerber / Excellon 文件能否被读取。
 *
 * 用官方导出：pcb_ManufactureData.getGerberFile(...)，参数按 api-types 定义：
 *   getGerberFile(fileName?, colorSilkscreen?, unit?, digitalFormat?, other?, layers?, objects?)
 *   other = { metallicDrillingInformation, nonMetallicDrillingInformation, drillTable, flyingProbeTestingFile }
 *
 * 返回：
 *   - 文件元信息（name/size/type）
 *   - 若可读文本：头部 2000 字符 + 是否含 Excellon 特征（"M48"、"T1C"、"X...Y..."）
 *   - 若为二进制（zip）：base64 头部交给 Python 判定魔数
 *
 * 只读不写盘：Python 侧拿到 base64 后可落盘再解析。
 */
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function errOf(e) {
  return {
    threw: true,
    name: (e && e.name) || 'Error',
    message: String((e && e.message) || e).slice(0, 400),
    code: e && e.code,
  };
}

const args = (__CLI__ && __CLI__.args) || {};
const out = { probe: 'S0-8', generatedAt: new Date().toISOString() };

async function ensurePcbOpen() {
  const info = { pcbCount: 0, tabId: null, ready: false, activated: false };
  try { if (eda.dmt_Project && eda.dmt_Project.waitForReady) await eda.dmt_Project.waitForReady(); } catch (e) { /* ignore */ }
  let pcbs = null;
  for (let i = 0; i < 20 && !(Array.isArray(pcbs) && pcbs.length); i++) {
    try { pcbs = await eda.dmt_Pcb.getAllPcbsInfo(); } catch (e) { pcbs = null; }
    if (!(Array.isArray(pcbs) && pcbs.length)) await sleep(500);
  }
  info.pcbCount = Array.isArray(pcbs) ? pcbs.length : 0;
  if (!info.pcbCount) return info;
  try { info.tabId = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid); } catch (e) { info.openError = errOf(e); return info; }
  try { info.ready = await eda.dmt_EditorControl.waitForDocumentReady(info.tabId, 45000); } catch (e) { info.readyError = errOf(e); }
  if (info.ready) {
    try { info.activated = await eda.dmt_EditorControl.activateDocument(info.tabId); } catch (e) { info.activateError = errOf(e); }
  }
  return info;
}

out.open = await ensurePcbOpen();
if (!out.open.activated) { out.ok = false; out.note = 'pcb not activated'; return out; }

const other = {
  metallicDrillingInformation: true,
  nonMetallicDrillingInformation: true,
  drillTable: true,
  flyingProbeTestingFile: false,
};

let file = null;
try {
  // 注意：第 4 参 digitalFormat 不传（undefined），其它参数按位置
  file = await eda.pcb_ManufactureData.getGerberFile('S0_GERBER', false, undefined, undefined, other);
  out.gotFile = !!file;
} catch (e) {
  out.exportError = errOf(e);
}
if (!file) { out.ok = false; out.note = 'getGerberFile returned nothing'; return out; }

out.file = {
  name: file.name || null,
  size: typeof file.size === 'number' ? file.size : null,
  type: file.type || null,
  hasText: typeof file.text === 'function',
  hasArrayBuffer: typeof file.arrayBuffer === 'function',
};

// 首字节探魔数：PK = zip；否则当文本读头部
try {
  if (typeof file.arrayBuffer === 'function') {
    const buf = await file.arrayBuffer();
    const bytes = new Uint8Array(buf.slice(0, 16));
    out.headHex = Array.from(bytes).map((b) => b.toString(16).padStart(2, '0')).join(' ');
    out.headAscii = Array.from(bytes).map((b) => (b >= 32 && b < 127 ? String.fromCharCode(b) : '.')).join('');
    out.isZip = bytes[0] === 0x50 && bytes[1] === 0x4b; // "PK"
    // 全量 base64（供 Python zipfile 解析）；若过大（>2MB）只传头部
    if (buf.byteLength <= 2 * 1024 * 1024) {
      const u8 = new Uint8Array(buf);
      let s = '';
      for (let i = 0; i < u8.length; i += 0x8000) {
        s += String.fromCharCode.apply(null, u8.subarray(i, Math.min(i + 0x8000, u8.length)));
      }
      try { out.base64 = btoa(s); } catch (e) { out.base64Error = errOf(e); }
    } else {
      out.tooLarge = buf.byteLength;
    }
  }
} catch (e) {
  out.readError = errOf(e);
}

// 文本特征（若本身是文本 Gerber 或 zip 解出的文本）
try {
  if (typeof file.text === 'function' && !out.isZip) {
    const t = await file.text();
    out.textHead = t.slice(0, 2000);
    out.textLen = t.length;
    out.gerberLike = /%FS|%MO|%TF/.test(t);
    out.excellonLike = /M48/.test(t) || /\bT\d+C\b/.test(t);
  }
} catch (e) { out.textError = errOf(e); }

out.ok = out.gotFile;
return out;
