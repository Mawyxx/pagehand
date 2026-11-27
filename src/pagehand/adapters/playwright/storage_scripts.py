"""Playwright storage scripts — JS literals with no interpolated values.

Why a separate module: the adapter stays under the file-size cap and the scripts
are reviewed as data, not mixed with result mapping.
"""

from __future__ import annotations

READ_SCRIPT = (
    "(arg) => { const origin = location.origin;"
    " if (arg.origin && arg.origin !== origin) return {error: 'origin_mismatch'};"
    " const s = arg.kind === 'session' ? sessionStorage : localStorage;"
    " const items = {};"
    " for (let i = 0; i < s.length; i += 1) { const k = s.key(i); items[k] = s.getItem(k); }"
    " return {origin: origin, items: items}; }"
)
SET_SCRIPT = (
    "(arg) => { const origin = location.origin;"
    " if (arg.origin && arg.origin !== origin) return {error: 'origin_mismatch'};"
    " const s = arg.kind === 'session' ? sessionStorage : localStorage;"
    " s.setItem(arg.key, arg.value); return {ok: true}; }"
)
DELETE_SCRIPT = (
    "(arg) => { const origin = location.origin;"
    " if (arg.origin && arg.origin !== origin) return {error: 'origin_mismatch'};"
    " const s = arg.kind === 'session' ? sessionStorage : localStorage;"
    " s.removeItem(arg.key); return {ok: true}; }"
)
CLEAR_SCRIPT = (
    "(arg) => { const origin = location.origin;"
    " if (arg.origin && arg.origin !== origin) return {error: 'origin_mismatch'};"
    " const s = arg.kind === 'session' ? sessionStorage : localStorage;"
    " const count = s.length; s.clear(); return {cleared: count}; }"
)
IDB_LIST_SCRIPT = (
    "async () => { if (!self.indexedDB) return {error: 'unsupported'};"
    " if (!indexedDB.databases) return {error: 'unsupported'};"
    " const dbs = await indexedDB.databases();"
    " return {databases: dbs.map((db) => ({name: db.name, version: db.version || 0}))}; }"
)
IDB_STORES_SCRIPT = (
    "async (arg) => { if (!self.indexedDB) return {error: 'unsupported'};"
    " const db = await new Promise((resolve, reject) => {"
    " const req = indexedDB.open(arg.db);"
    " req.onsuccess = () => resolve(req.result);"
    " req.onerror = () => reject(req.error); });"
    " const names = Array.from(db.objectStoreNames); db.close(); return {stores: names}; }"
)
IDB_KEYS_SCRIPT = (
    "async (arg) => { if (!self.indexedDB) return {error: 'unsupported'};"
    " const db = await new Promise((resolve, reject) => {"
    " const req = indexedDB.open(arg.db);"
    " req.onsuccess = () => resolve(req.result);"
    " req.onerror = () => reject(req.error); });"
    " const keys = await new Promise((resolve, reject) => {"
    " const tx = db.transaction(arg.store, 'readonly');"
    " const req = tx.objectStore(arg.store).getAllKeys();"
    " req.onsuccess = () => resolve(req.result);"
    " req.onerror = () => reject(req.error); });"
    " db.close(); return {keys: keys.slice(0, arg.limit).map(String)}; }"
)
IDB_GET_SCRIPT = (
    "async (arg) => { const db = await new Promise((resolve, reject) => {"
    " const req = indexedDB.open(arg.db);"
    " req.onsuccess = () => resolve(req.result);"
    " req.onerror = () => reject(req.error); });"
    " const value = await new Promise((resolve, reject) => {"
    " const tx = db.transaction(arg.store, 'readonly');"
    " const req = tx.objectStore(arg.store).get(arg.key);"
    " req.onsuccess = () => resolve(req.result);"
    " req.onerror = () => reject(req.error); });"
    " db.close(); return {found: value !== undefined, value: value === undefined ? null : value}; }"
)
IDB_PUT_SCRIPT = (
    "async (arg) => { const db = await new Promise((resolve, reject) => {"
    " const req = indexedDB.open(arg.db);"
    " req.onsuccess = () => resolve(req.result);"
    " req.onerror = () => reject(req.error); });"
    " await new Promise((resolve, reject) => {"
    " const tx = db.transaction(arg.store, 'readwrite');"
    " const req = tx.objectStore(arg.store).put(arg.value, arg.key);"
    " req.onsuccess = () => resolve(req.result);"
    " req.onerror = () => reject(req.error); });"
    " db.close(); return {ok: true}; }"
)
IDB_DELETE_SCRIPT = (
    "async (arg) => { const db = await new Promise((resolve, reject) => {"
    " const req = indexedDB.open(arg.db);"
    " req.onsuccess = () => resolve(req.result);"
    " req.onerror = () => reject(req.error); });"
    " await new Promise((resolve, reject) => {"
    " const tx = db.transaction(arg.store, 'readwrite');"
    " const req = tx.objectStore(arg.store).delete(arg.key);"
    " req.onsuccess = () => resolve(req.result);"
    " req.onerror = () => reject(req.error); });"
    " db.close(); return {ok: true}; }"
)
CACHE_LIST_SCRIPT = "async (arg) => { if (!self.caches) return {error: 'unsupported'}; return {names: await caches.keys()}; }"
CACHE_KEYS_SCRIPT = (
    "async (arg) => { if (!self.caches) return {error: 'unsupported'};"
    " const cache = await caches.open(arg.name);"
    " const requests = await cache.keys();"
    " return {keys: requests.slice(0, arg.limit).map((item) => item.url)}; }"
)
CACHE_DELETE_SCRIPT = (
    "async (arg) => { if (!self.caches) return {error: 'unsupported'};"
    " return {deleted: await caches.delete(arg.name)}; }"
)
