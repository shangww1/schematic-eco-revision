'use strict';
// Save is NOT trusted: headless save() may return true without touching disk.
// Verify with SYS_FileSystem; Python side additionally hashes .esch2 files.

const a = __CLI__.args || {};
if (!a.diskFile) throw new Error('args.diskFile required');

let exists = null;
let probeError = null;
try {
  if (eda.sys_FileSystem && eda.sys_FileSystem.existsPathInFileSystem) {
    exists = await eda.sys_FileSystem.existsPathInFileSystem(String(a.diskFile));
  }
} catch (e) {
  // external-interaction permission may be disabled; Python-side disk check is authoritative
  probeError = String(e && e.message ? e.message : e);
}

const saved = await eda.sch_Document.save();
if (saved === false) throw new Error('sch_Document.save returned false');

return {
  saved,
  diskFile: String(a.diskFile),
  existsInFileSystem: exists,
  probeError,
  note: 'save() true is NOT trusted; Python-side .esch2 size/mtime/sha256 readback is mandatory'
};
