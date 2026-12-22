#!/usr/bin/env python3
"""Run backups.
backup_run.py --due              every batch whose schedule says it is due
backup_run.py --batch <name>     one batch now   (add --preprocessed once the agent did its preprocess.md steps)
backup_run.py --all              every batch now
backup_run.py --start            for a start item: report the last runs' failures (NOTIFY:), name batches that
                                 wait on the agent (CONTEXT:), and start due batches in the background, detached,
                                 so a long backup never holds up the session
--dry-run                        list what would be copied, change nothing
Each batch: read its manifests (append-only lists), copy the files into a staging folder (text files with
secrets taken out unless the batch is unredacted), run its preprocess script if it has one, then copy the
staging folder to a new dated folder at the destination and check every file's checksum (method copy),
or hand the staging folder to the batch's own command (method command). Missing files are a warning.
Exit 0 = ok, 1 = warnings, 2 = a batch failed. Log: Logs/Backups/YYYY-MM/yyyymmdd_backups.log."""
import os, shutil, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backup_common as bc

def lock(name):
    p = os.path.join(bc.STATE, name + ".lock")
    os.makedirs(bc.STATE, exist_ok=True)
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        os.write(fd, str(os.getpid()).encode()); os.close(fd)
        return p
    except FileExistsError:
        try:
            pid = int(open(p).read().strip() or 0)
            os.kill(pid, 0)
            return None                       # another run of this batch is going
        except (ValueError, OSError):
            os.remove(p)                      # left by a run that died
            return lock(name)

def stage(b, staging, dry):
    """Copy the manifest's files into staging, mirroring their absolute paths. Returns counts and problems."""
    copied, redacted, missing, skipped_raw = 0, 0, [], []
    for entry, raw in bc.manifest_entries(b):
        if raw and b["redact"]:
            skipped_raw.append(entry); continue
        files = list(bc.expand(entry))
        if not files:
            missing.append(entry); continue
        for src in files:
            rel = os.path.abspath(src).lstrip(os.sep).replace(":", "")
            dst = os.path.join(staging, rel)
            copied += 1
            if dry:
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            data = open(src, "rb").read()
            if b["redact"] and not raw and len(data) <= bc.TEXT_LIMIT and b"\0" not in data[:8192]:
                try:
                    text = data.decode("utf-8")
                    new = bc.redact(text)
                    if new != text:
                        redacted += 1
                    data = new.encode("utf-8")
                except UnicodeDecodeError:
                    pass
            with open(dst, "wb") as f:
                f.write(data)
            shutil.copystat(src, dst)
    return copied, redacted, missing, skipped_raw

def run_batch(name, preprocessed=False, dry=False):
    b = bc.batch(name)
    res = {"batch": name, "status": "ok", "notes": [], "dest": ""}
    if b["agent_steps"] and not preprocessed:
        res.update(status="waits", notes=[f"waits on the agent: follow {b['agent_steps']}, then run "
                                          f"backup_run.py --batch {name} --preprocessed"])
        return res
    if b["method"] == "copy" and not b["dest"]:
        res.update(status="error", notes=["no destination: set BACKUP_DEFAULT_DEST or DEST in batch.env"])
        return res
    lk = None if dry else lock(name)
    if not dry and not lk:
        res.update(status="warn", notes=["skipped: this batch is already running"])
        return res
    st = bc.load_state(name)
    st["last_try"] = time.time()
    stamp = f"{bc.now():%Y%m%d-%H%M%S}"
    staging = os.path.join(bc.STATE, "staging", f"{name}-{stamp}")
    try:
        copied, redacted, missing, skipped_raw = stage(b, staging, dry)
        res["notes"].append(f"{copied} file(s)" + (f", secrets taken out of {redacted}" if redacted else "")
                            + (", redacted" if b["redact"] else ", NOT redacted (as asked)"))
        if missing:
            res["status"] = "warn"
            res["notes"].append("missing (skipped): " + "; ".join(missing[:20]) + (f" and {len(missing) - 20} more" if len(missing) > 20 else ""))
        if skipped_raw:
            res["notes"].append("left out because they can't be redacted: " + "; ".join(skipped_raw))
        if dry:
            return res
        if b["preprocess"]:
            script = os.path.join(b["dir"], "scripts", b["preprocess"])
            r = subprocess.run(["bash", script] if script.endswith(".sh") else [sys.executable, "-I", script],
                               env=dict(os.environ, BACKUP_STAGING=staging, BACKUP_BATCH=name),
                               capture_output=True, text=True, timeout=3600)
            if r.returncode != 0:
                raise RuntimeError(f"preprocess {b['preprocess']} exit {r.returncode}: {(r.stderr or r.stdout)[-2000:]}")
        if b["method"] == "copy":
            dest = os.path.join(b["dest"], name, stamp)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.isdir(staging):
                shutil.copytree(staging, dest)
            else:
                os.makedirs(dest)
            if b["verify"]:
                bad = []
                for dirpath, _, fns in os.walk(staging):
                    for fn in fns:
                        s = os.path.join(dirpath, fn)
                        d = os.path.join(dest, os.path.relpath(s, staging))
                        if not os.path.exists(d) or bc.sha256_file(s) != bc.sha256_file(d):
                            bad.append(os.path.relpath(s, staging))
                if bad:
                    raise RuntimeError(f"{len(bad)} file(s) differ after copying: " + "; ".join(bad[:10]))
                res["notes"].append("checksums match")
            res["dest"] = dest
            runs = sorted(d for d in os.listdir(os.path.join(b["dest"], name)) if d[:8].isdigit())
            for old in runs[:-b["keep"]] if b["keep"] > 0 else []:
                shutil.rmtree(os.path.join(b["dest"], name, old), ignore_errors=True)
        elif b["method"] == "command":
            cmd = b["command"] or os.path.join(b["dir"], "scripts", "backup.sh")
            r = subprocess.run(["bash", "-c", cmd] if b["command"] else ["bash", cmd],
                               env=dict(os.environ, BACKUP_STAGING=staging, BACKUP_BATCH=name, BACKUP_DEST=b["dest"],
                                        BACKUP_STAMP=stamp),
                               capture_output=True, text=True, timeout=6 * 3600)
            if r.returncode != 0:
                raise RuntimeError(f"backup command exit {r.returncode}: {(r.stderr or r.stdout)[-2000:]}")
            res["notes"].append("command ok" + (f": {r.stdout.strip()[-300:]}" if r.stdout.strip() else ""))
        else:
            raise RuntimeError(f"unknown method {b['method']!r} (copy or command)")
        st.update(last_ok=time.time(), last_status=res["status"], last_dest=res["dest"], last_error="")
    except Exception as e:
        res["status"] = "error"
        res["notes"].append(f"{type(e).__name__}: {e}")
        st.update(last_status="error", last_error=str(e)[:500], reported=False)
    finally:
        if not dry:
            shutil.rmtree(staging, ignore_errors=True)
            bc.save_state(name, st)
            if lk:
                os.remove(lk)
    return res

def log(results):
    if not results:
        return None
    t = bc.now()
    path = os.path.join(bc.LOG_DIR, f"{t:%Y-%m}", f"{t:%Y%m%d}_backups.log")
    text = "".join(f"\nTime: {t.isoformat(timespec='seconds')}\nBatch: {r['batch']}\nStatus: {r['status']}\n"
                   f"Destination: {r['dest'] or '-'}\nOutput: {' | '.join(r['notes'])}\n" for r in results)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)
    return path

def start():
    """Start item: report, then start due batches detached, and return at once."""
    for n in bc.batch_names():
        st = bc.load_state(n)
        if st.get("last_status") == "error" and not st.get("reported"):
            print(f"NOTIFY: the {n} backup failed: {st.get('last_error', '')[:300]} (details in Logs/Backups)")
            st["reported"] = True
            bc.save_state(n, st)
    due = [n for n in bc.batch_names() if bc.due(n)]
    waits = [n for n in due if bc.batch(n)["agent_steps"]]
    for n in waits:
        print(f"CONTEXT: scheduled-backups: the {n} backup is due and needs your steps first: follow "
              f"{bc.batch(n)['agent_steps']}, then run backup_run.py --batch {n} --preprocessed")
    go = [n for n in due if n not in waits]
    if go:
        args = [sys.executable, "-I", os.path.abspath(__file__)] + sum((["--batch", n] for n in go), [])
        subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        print(f"backups started in the background: {', '.join(go)}")
    else:
        print("backups: nothing due")
    return 0

def main():
    a = sys.argv[1:]
    if "--start" in a:
        return start()
    dry = "--dry-run" in a
    pre = "--preprocessed" in a
    if "--all" in a:
        names = bc.batch_names()
    elif "--due" in a:
        names = [n for n in bc.batch_names() if bc.due(n)]
    else:
        names = [a[i + 1] for i, x in enumerate(a) if x == "--batch" and i + 1 < len(a)]
        unknown = [n for n in names if n not in bc.batch_names()]
        if unknown or not names:
            print(__doc__ if not names else f"no such batch: {', '.join(unknown)}"); return 2
    results = [run_batch(n, preprocessed=pre, dry=dry) for n in names]
    path = None if dry else log(results)
    for r in results:
        print(f"{r['batch']}: {r['status']}: " + " | ".join(r["notes"]) + (f" -> {r['dest']}" if r["dest"] else ""))
    if path and any(r["status"] != "ok" for r in results):
        print("log: " + path)
    if not names:
        print("backups: nothing due")
    return 2 if any(r["status"] == "error" for r in results) else 1 if any(r["status"] in ("warn", "waits") for r in results) else 0

if __name__ == "__main__":
    sys.exit(main())
