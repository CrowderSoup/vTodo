// Cloudflare D1 limits, shared by the local stand-ins in vUpload, vHub, vPages and the move tools.
// Documented limits: SQL statement 100,000 bytes; value or row 2,000,000 bytes; 100 bound
// parameters; at most 5 SELECTs in one UNION; LIKE/GLOB patterns at most 50 bytes.
export const D1_LIMITS = {
	sqlBytes: 100_000,
	valueBytes: 2_000_000,
	params: 100,
	unionSelects: 5,
	likeBytes: 50,
};
export const OBJECT_LIMITS = { valueBytes: 2_000_000, requestBytes: 30_000_000 };

function fail(message) {
	const e = new Error("D1_ERROR: " + message);
	e.name = "D1LimitError";
	throw e;
}

export function checkDOValueBytes(label, bytes) {
	if (bytes > OBJECT_LIMITS.valueBytes) throw new Error(`Durable Object ${label} is ${bytes} bytes; the limit is ${OBJECT_LIMITS.valueBytes}`);
}

export function checkDORowValues(values) {
	let total = 0;
	for (const v of values) {
		const b = v instanceof Uint8Array || v instanceof ArrayBuffer ? v.byteLength : typeof v === "string" ? Buffer.byteLength(v, "utf8") : 0;
		checkDOValueBytes("value", b);
		total += b;
	}
	if (total > OBJECT_LIMITS.valueBytes) throw new Error(`Durable Object row is ${total} bytes; the limit is ${OBJECT_LIMITS.valueBytes}`);
}

export function checkDOValueRows(rows) {
	for (const row of rows) checkDORowValues(row);
}

export function valueBytes(v) {
	if (v === null || v === undefined) return 0;
	if (typeof v === "string") return Buffer.byteLength(v, "utf8");
	if (v instanceof ArrayBuffer) return v.byteLength;
	if (ArrayBuffer.isView(v)) return v.byteLength;
	if (typeof v === "number" || typeof v === "boolean") return String(v).length;
	try { return Buffer.byteLength(JSON.stringify(v), "utf8"); } catch { return String(v).length; }
}

function rowBytes(row) {
	if (row === null || row === undefined) return 0;
	if (Array.isArray(row)) return row.reduce((n, v) => n + valueBytes(v), 0);
	if (typeof row === "object") {
		let n = 0;
		for (const v of Object.values(row)) n += valueBytes(v);
		return n;
	}
	return valueBytes(row);
}

export function checkD1Params(params) {
	if (!Array.isArray(params)) return;
	if (params.length > D1_LIMITS.params) fail(`query has ${params.length} parameters; the limit is ${D1_LIMITS.params}`);
	let total = 0;
	for (const v of params) {
		const b = valueBytes(v);
		if (b > D1_LIMITS.valueBytes) fail(`value is ${b} bytes; the limit is ${D1_LIMITS.valueBytes}`);
		total += b;
	}
	if (total > D1_LIMITS.valueBytes) fail(`row values are ${total} bytes; the limit is ${D1_LIMITS.valueBytes}`);
}

export function checkD1Rows(rows) {
	if (rows === null || rows === undefined) return;
	const list = Array.isArray(rows) ? rows : [rows];
	for (const row of list) {
		if (row && typeof row === "object" && !Array.isArray(row) && "results" in row) {
			checkD1Rows(row.results);
			continue;
		}
		if (Array.isArray(row)) {
			for (const v of row) {
				const b = valueBytes(v);
				if (b > D1_LIMITS.valueBytes) fail(`value is ${b} bytes; the limit is ${D1_LIMITS.valueBytes}`);
			}
		} else if (row && typeof row === "object") {
			for (const v of Object.values(row)) {
				const b = valueBytes(v);
				if (b > D1_LIMITS.valueBytes) fail(`value is ${b} bytes; the limit is ${D1_LIMITS.valueBytes}`);
			}
		}
		const b = rowBytes(row);
		if (b > D1_LIMITS.valueBytes) fail(`row is ${b} bytes; the limit is ${D1_LIMITS.valueBytes}`);
	}
}

function sqlTokens(sql) {
	const out = [];
	let i = 0;
	let anon = 0;
	const n = sql.length;
	while (i < n) {
		const c = sql[i];
		if (c === "-" && sql[i + 1] === "-") {
			i += 2;
			while (i < n && sql[i] !== "\n") i++;
			continue;
		}
		if (c === "/" && sql[i + 1] === "*") {
			i += 2;
			while (i < n && !(sql[i] === "*" && sql[i + 1] === "/")) i++;
			i += 2;
			continue;
		}
		if (c === "'") {
			let j = i + 1;
			let value = "";
			while (j < n) {
				if (sql[j] === "'") {
					if (sql[j + 1] === "'") { value += "'"; j += 2; continue; }
					j++;
					break;
				}
				value += sql[j++];
			}
			out.push({ type: "string", value });
			i = j;
			continue;
		}
		if (c === '"' || c === "`" || c === "[") {
			const end = c === "[" ? "]" : c;
			let j = i + 1;
			while (j < n) {
				if (sql[j] === end) {
					if (end !== "]" && sql[j + 1] === end) { j += 2; continue; }
					j++;
					break;
				}
				j++;
			}
			i = j;
			continue;
		}
		if (/[A-Za-z_]/.test(c)) {
			let j = i + 1;
			while (j < n && /[A-Za-z0-9_]/.test(sql[j])) j++;
			out.push({ type: "word", value: sql.slice(i, j).toUpperCase() });
			i = j;
			continue;
		}
		if (c === "?") {
			let j = i + 1;
			while (j < n && /[0-9]/.test(sql[j])) j++;
			if (j > i + 1) out.push({ type: "param", index: Number(sql.slice(i + 1, j)) - 1 });
			else { out.push({ type: "param", index: anon }); anon++; }
			i = j;
			continue;
		}
		if ((c === ":" || c === "@" || c === "$") && /[A-Za-z_]/.test(sql[i + 1] ?? "")) {
			let j = i + 2;
			while (j < n && /[A-Za-z0-9_]/.test(sql[j])) j++;
			out.push({ type: "named", value: sql.slice(i + 1, j) });
			i = j;
			continue;
		}
		i++;
	}
	return out;
}

export function checkD1Sql(sql, params = []) {
	if (typeof sql !== "string") return;
	const bytes = Buffer.byteLength(sql, "utf8");
	if (bytes > D1_LIMITS.sqlBytes) fail(`SQL statement is ${bytes} bytes; the limit is ${D1_LIMITS.sqlBytes}`);
	if (Array.isArray(params) && params.length > 0) checkD1Params(params);
	const tokens = sqlTokens(sql);
	let unions = 0;
	for (const tok of tokens) if (tok.type === "word" && tok.value === "UNION") unions++;
	if (unions >= D1_LIMITS.unionSelects) fail(`query has more than ${D1_LIMITS.unionSelects} SELECTs in one UNION`);
	for (let i = 0; i < tokens.length; i++) {
		const tok = tokens[i];
		if (tok.type !== "word" || (tok.value !== "LIKE" && tok.value !== "GLOB")) continue;
		let j = i + 1;
		while (j < tokens.length && tokens[j].type === "word" && (tokens[j].value === "NOT" || tokens[j].value === "ESCAPE")) j++;
		const next = tokens[j];
		if (!next) continue;
		let pattern = null;
		if (next.type === "string") pattern = next.value;
		else if (next.type === "param") {
			const p = next.index;
			if (Array.isArray(params) && p >= 0 && p < params.length && typeof params[p] === "string") pattern = params[p];
		}
		if (pattern !== null) {
			const b = Buffer.byteLength(pattern, "utf8");
			if (b > D1_LIMITS.likeBytes) fail(`${tok.value} pattern is ${b} bytes; the limit is ${D1_LIMITS.likeBytes}`);
		}
	}
}

const RAW = Symbol("d1_raw");

function wrapStatement(stmt, sql, params) {
	checkD1Sql(sql, params);
	return new Proxy(stmt, {
		get(target, prop) {
			if (prop === RAW) return target;
			if (prop === "bind") return (...args) => {
				checkD1Sql(sql, args);
				return wrapStatement(target.bind(...args), sql, args);
			};
			if (prop === "all") return async (...args) => {
				checkD1Params(args);
				const out = await target.all(...args);
				if (out && Array.isArray(out.results)) checkD1Rows(out.results);
				return out;
			};
			if (prop === "first") return async (...args) => {
				checkD1Params(args);
				const out = await target.first(...args);
				if (out) checkD1Rows(out);
				return out;
			};
			if (prop === "raw") return async (...args) => {
				const out = await target.raw(...args);
				if (Array.isArray(out)) {
					const first = args[0] && typeof args[0] === "object" && args[0].columnNames ? out.slice(1) : out;
					checkD1Rows(first);
				}
				return out;
			};
			if (prop === "run") return async (...args) => {
				checkD1Params(args);
				return target.run(...args);
			};
			const v = Reflect.get(target, prop, target);
			return typeof v === "function" ? v.bind(target) : v;
		},
	});
}

export function wrapD1(db) {
	if (!db) return db;
	return new Proxy(db, {
		get(target, prop) {
			if (prop === "prepare") return (sql) => { checkD1Sql(sql); return wrapStatement(target.prepare(sql), sql, []); };
			if (prop === "exec") return (sql) => { checkD1Sql(sql); return target.exec(sql); };
			if (prop === "batch") return async (stmts) => {
				const raw = [];
				for (const s of stmts) {
					if (!s) continue;
					raw.push(s[RAW] ?? s);
				}
				const out = await target.batch(raw);
				if (Array.isArray(out)) for (const item of out) if (item && Array.isArray(item.results)) checkD1Rows(item.results);
				return out;
			};
			const v = Reflect.get(target, prop, target);
			return typeof v === "function" ? v.bind(target) : v;
		},
	});
}

export function wrapD1Env(env) {
	if (!env || !env.DB) return env;
	const db = wrapD1(env.DB);
	return new Proxy(env, {
		get(target, prop) {
			if (prop === "DB") return db;
			const v = Reflect.get(target, prop, target);
			return typeof v === "function" ? v.bind(target) : v;
		},
	});
}
