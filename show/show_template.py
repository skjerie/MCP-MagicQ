"""Template: a show to a track from palettes with fan times and bumps (no FX, no mouse). Copy it per track.

1. Fill in RIG and PLAN with YOUR group and palette ids, set READY = True.
2. python show/show_template.py plan | csv     then the operator imports the CSV (Make Cues) on the target playback
3. python show/show_template.py test 1         look in the programmer, nothing is recorded
4. python show/show_template.py build [--from N] [--to N]      merges the looks into the imported cues
5. python show/show_template.py verify         loads every cue and compares it with the plan
"""
import json, pathlib, re, sys, time
ROOT = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))

READY = False                     # True only after the ids below are yours
PB = 1                            # target playback on the CURRENT page
NAME = pathlib.Path(__file__).stem
CSV, PROGRESS = ROOT / "out" / f"{NAME}.csv", ROOT / "out" / f"{NAME}_progress.json"

# EXAMPLE ids - replace all of them. Groups in one list must not overlap; the order is the fan order.
LEFT, RIGHT = [1], [2]
ON, OFF = 1, 2                    # intensity palettes 100 % and 0 %
WHITE, BLUE = 1, 2                # colour palettes
POS_A = 1                         # position palette


def L(groups, i=None, c=None, p=None):
    """one layer: groups and (palette, time) for intensity, colour, position"""
    return groups, i, c, p


# (seconds, cue name, comment, layers). Each cue lists every group that must stay lit.
PLAN = [
    (0.00, "HIT", "all white at once", [L(LEFT + RIGHT, (ON, "0"), (WHITE, "0"), (POS_A, "0"))]),
    (0.30, "TAIL", "fade from the centre", [L(LEFT + RIGHT, (OFF, "0.3*-"))]),
    (2.00, "WAVE", "blue, mirrored", [L(LEFT, (ON, "1*"), (BLUE, "0")), L(RIGHT, (ON, "1*/"), (BLUE, "0"))]),
    (6.00, "END", "blackout", [L(LEFT + RIGHT, (OFF, "1"))]),
]

COLS = {"intensity_palette": slice(3, 4), "position": slice(4, 6), "colour": slice(6, None)}


def kinds(layer):
    return [(k, v) for k, v in zip(("intensity_palette", "colour", "position"), layer[1:]) if v]


def check(g, groups, want, whole):
    """every group must have a value and exactly this time for each palette, and nothing else may be in the programmer"""
    val, tim = g.programmer_table(1), g.programmer_table(4)
    if set(val) != set(whole):
        return f"programmer has groups {sorted(val)}, wanted {sorted(whole)}"
    for n in groups:
        for kind, sl in COLS.items():
            v, t = [x for x in val[n][sl] if x], {x for x in tim.get(n, [])[sl] if x}
            if kind not in want and v:
                return f"group {n}: unexpected {kind} {v[0]}"
            if kind in want and (not v or t != {want[kind]}):
                return f"group {n}: {kind} {v[:1]} time {t}, wanted {want[kind]}"
    return None


def run(E, g, idx, record):
    _, name, _, layers = PLAN[idx - 1]
    E.clear_programmer(); time.sleep(0.5)
    if g.programmer_table(1):
        raise SystemExit("the programmer does not clear - stopped")
    seen, done = [], []
    for layer in layers:
        groups = layer[0]
        for n in range(6):                           # retyping is idempotent
            try:
                if not E.select_groups(groups).get("ok"):
                    raise OSError("select failed")
                time.sleep(0.25)
                want = {k: g.palette_timed(k, *v) for k, v in kinds(layer)}
                time.sleep(0.25)
                err = check(g, groups, want, set(seen) | set(groups))
            except (RuntimeError, OSError, ValueError) as exc:
                err = str(exc)
            if not err:
                break
            print(f"   {name} {groups} try {n + 1}: {err}", flush=True); time.sleep(0.8)
        else:
            E.clear_programmer(); raise SystemExit(f"cue {idx} {name}: layer {groups} failed - cue not recorded")
        seen += groups; done.append((groups, want))
    for groups, want in done:
        err = check(g, groups, want, seen)
        if err:
            E.clear_programmer(); raise SystemExit(f"cue {idx} {name}: {err} - cue not recorded")
    if record:
        r = E.record_cue(PB, idx, "merge", confirm=True, clear_after=False)
        if not r.get("ok"):
            raise SystemExit(f"cue {idx}: {r}")
        time.sleep(0.8)
        E.clear_programmer()


def stack(E):
    """rows of the cue stack shown for the selected playback: cue id, name, wait, halt, Q number"""
    rows = [[re.sub("<[^>]*>", "", c).strip() for c in r.split("<TD>")[1:]] for r in E.mq.http_get("cue_stack").split("<TR>")]
    return [(c[1], c[2], c[3], c[4], int(re.match(r"Q(\d+)", c[7]).group(1))) for c in rows if len(c) > 8 and re.match(r"\d+\.\d\d$", c[1])]


def tc(s, sep=":"):
    cs = round(s * 100); return f"{cs // 360000:02d}{sep}{cs // 6000 % 60:02d}{sep}{cs // 100 % 60:02d}.{cs % 100:02d}"


def main(cmd, a):
    assert all(x[0] < y[0] for x, y in zip(PLAN, PLAN[1:])), "cue times must grow"
    if cmd == "plan":
        for n, (t, name, note, _) in enumerate(PLAN, 1): print(f"{n:3d} {tc(t)} {name:14s} {note}")
        return
    if cmd == "csv":
        CSV.parent.mkdir(exist_ok=True)
        CSV.write_text("\r\n".join(["time,name,comment"] + [f"{tc(t)},{n},{c.replace(',', ' ')}" for t, n, c, _ in PLAN]) + "\r\n", encoding="utf-8")
        print(CSV); return
    if not READY:
        raise SystemExit("fill in your own group / palette ids first, then set READY = True")
    from magicq_mcp import gui
    from magicq_mcp.engine import Engine
    E = Engine(); g = gui.MagicQGui(f"http://{E.cfg.host}:{E.cfg.http_port}")
    if g.programmer_table(1):
        raise SystemExit("the programmer is not empty - record or clear it first")
    if cmd == "test":
        run(E, g, int(a[0]), False); print("look is in the programmer, nothing recorded"); return
    st = stack(E)
    names = [(x[1], x[2], x[3]) for x in st]
    want = [(p[1], tc(p[0], "/"), "Tc") for p in PLAN]
    if names != want:
        raise SystemExit(f"the selected playback does not hold the imported cues of this plan ({len(st)} cues shown, {len(PLAN)} planned)")
    if cmd == "build":
        done = json.loads(PROGRESS.read_text()) if PROGRESS.exists() else []
        lo = int(a[a.index("--from") + 1]) if "--from" in a else 1
        hi = int(a[a.index("--to") + 1]) if "--to" in a else len(PLAN)
        for n in range(lo, hi + 1):
            if n in done and "--from" not in a: continue
            t0 = time.time(); run(E, g, n, True); print(f"cue {n} {PLAN[n - 1][1]}: ok {time.time() - t0:.0f}s", flush=True)
            done = sorted({*done, n}); PROGRESS.parent.mkdir(exist_ok=True); PROGRESS.write_text(json.dumps(done))
    elif cmd == "verify":
        bad = 0
        for (t, name, _, layers), row in zip(PLAN, st):
            whole = {n for l in layers for n in l[0]}
            for wait in (0.5, 1.0, 1.5):
                E.clear_programmer(); time.sleep(0.25); E.rpc_raw(f"13,{row[4]}H"); time.sleep(wait)
                errs = [e for l in layers if (e := check(g, l[0], {k: gui.parse_palette_time(v[1])[1] for k, v in kinds(l)}, whole))]
                if not errs: break
            if errs: bad += 1; print(name, errs)
        E.clear_programmer(); print(f"{len(PLAN)} cues checked, problems: {bad}")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "plan", sys.argv[2:])
