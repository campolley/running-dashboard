import glob
import json
import os
import re
from datetime import datetime, timezone

# Adjust if you know your exact tested max HR (220 - 23 = 197)
MAX_HR = 197
RUN_TYPES = {"outdoor_run", "indoor_run", "running", "treadmill_running", "trail_running"}


def parse_iso(ts):
    if not ts or not isinstance(ts, str):
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def get_zone(bpm):
    pct = bpm / MAX_HR
    if pct >= 0.90: return "z5"
    if pct >= 0.80: return "z4"
    if pct >= 0.70: return "z3"
    if pct >= 0.60: return "z2"
    if pct >= 0.50: return "z1"
    return "z0"


def load_hr_samples(day_folders):
    samples = []
    for folder in day_folders:
        hr_path = os.path.join(folder, "samples", "heart_rate.json")
        if not os.path.isfile(hr_path):
            continue
        try:
            with open(hr_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except Exception:
            continue

        rows = raw if isinstance(raw, list) else (
            raw.get("samples") or raw.get("data") or raw.get("records") or []
        )
        for s in rows:
            if not isinstance(s, dict):
                continue
            ts_str = s.get("date") or s.get("start_date") or s.get("timestamp") or s.get("startDate")
            bpm = s.get("bpm") or s.get("value") or s.get("quantity") or s.get("heart_rate")
            dt = parse_iso(ts_str)
            if dt and isinstance(bpm, (int, float)) and bpm > 0:
                samples.append((dt, ts_str, float(bpm)))

    samples.sort(key=lambda x: x[0])
    return samples


def main():
    day_folders = sorted(
        d for d in os.listdir(".")
        if os.path.isdir(d) and re.match(r"^\d{4}-\d{2}-\d{2}$", d)
    )

    all_hr = load_hr_samples(day_folders)
    seen_ids = set()
    runs = []

    for day in day_folders:
        workouts_dir = os.path.join(day, "workouts")
        if not os.path.isdir(workouts_dir):
            continue

        for path in glob.glob(os.path.join(workouts_dir, "*")):
            if not os.path.isfile(path):
                continue
            try:
                with open(path, "r", encoding="utf-8") as f:
                    w = json.load(f)
            except Exception:
                continue

            w_type = (w.get("type") or w.get("activity") or "").lower()
            if w_type not in RUN_TYPES:
                continue

            wid = w.get("id") or os.path.basename(path)
            if wid in seen_ids:
                continue
            seen_ids.add(wid)

            start_str = w.get("start_date") or w.get("start_datetime")
            end_str = w.get("end_date") or w.get("end_datetime")
            start_dt = parse_iso(start_str)
            end_dt = parse_iso(end_str)
            if not start_dt or not end_dt:
                continue

            duration_sec = w.get("duration_seconds") or max((end_dt - start_dt).total_seconds(), 1)
            duration_min = duration_sec / 60.0
            distance_m = w.get("distance_meters") or ((w.get("distance_km") or 0) * 1000.0)
            miles = distance_m / 1609.344

            # Match HR samples inside this run's start/end window
            run_hr = [(ts, bpm) for dt, ts, bpm in all_hr if start_dt <= dt <= end_dt]
            bpms = [bpm for _, bpm in run_hr]

            avg_hr = round(sum(bpms) / len(bpms), 1) if bpms else None
            max_hr = round(max(bpms)) if bpms else None

            zones = {"z1": 0.0, "z2": 0.0, "z3": 0.0, "z4": 0.0, "z5": 0.0}
            if bpms:
                counts = {"z0": 0, "z1": 0, "z2": 0, "z3": 0, "z4": 0, "z5": 0}
                for b in bpms:
                    counts[get_zone(b)] += 1
                total = len(bpms)
                for z in zones:
                    zones[z] = round((counts[z] / total) * duration_min, 1)

            # Efficiency Factor: (meters/min) / avg_hr * 100
            ef = None
            if distance_m > 0 and avg_hr:
                ef = round(((distance_m / duration_min) / avg_hr) * 100, 1)

            pace_min_per_mile = round(duration_min / miles, 2) if miles > 0 else None

            # Downsample HR chart points to max ~120 points per run to keep data.json fast
            step = max(1, len(run_hr) // 120)
            hr_series = [{"t": ts, "bpm": round(bpm)} for ts, bpm in run_hr[::step]]

            runs.append({
                "id": wid,
                "day": day,
                "start_datetime": start_str,
                "activity": w_type,
                "label": w_type.replace("_", " ").title(),
                "miles": round(miles, 2),
                "duration_min": round(duration_min, 1),
                "pace_min_per_mile": pace_min_per_mile,
                "calories": round(w.get("active_energy_kcal") or 0),
                "avg_hr": avg_hr,
                "max_hr": max_hr,
                "efficiency": ef,
                "zones": zones,
                "hr_series": hr_series,
            })

    runs.sort(key=lambda r: r["start_datetime"])

    with open("data.json", "w", encoding="utf-8") as f:
        json.dump({
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "max_hr_setting": MAX_HR,
            "runs": runs,
        }, f, indent=2)

    print(f"Built data.json with {len(runs)} runs from {len(day_folders)} day folders.")


if __name__ == "__main__":
    main()
