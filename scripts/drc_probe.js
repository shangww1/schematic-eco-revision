'use strict';
// Detailed DRC + boolean gate. In strict mode warnings also fail the boolean gate,
// so the PASS criterion is errorCount===0, not gate===true.

const violations = await eda.sch_Drc.check(true, false, true);
const gate = await eda.sch_Drc.check(true, false, false);
const list = Array.isArray(violations) ? violations : [];
const normalize = (v) => {
  if (typeof v === 'string') return { type: 'unknown', message: v };
  return {
    type: String((v && (v.type || v.level)) || 'unknown'),
    rule: String((v && v.rule) || ''),
    primitives: Array.isArray(v && v.primitives) ? v.primitives.slice(0, 5) : [],
    message: String((v && (v.message || v.description)) || '').slice(0, 500)
  };
};
const items = list.map(normalize);
const errors = items.filter((v) => v.type === 'fatalError' || v.type === 'error');
const warns = items.filter((v) => v.type === 'warn');

return {
  gate,
  rawCount: list.length,
  errorCount: errors.length,
  warnCount: warns.length,
  errors: errors.slice(0, 50),
  warnings: warns.slice(0, 50),
  raw: JSON.stringify(list.filter((v) => v && (v.type === 'error' || v.type === 'fatalError')).slice(0, 10)),
  note: 'PASS criterion is errorCount===0; warnings are recorded but not treated as failure'
};
