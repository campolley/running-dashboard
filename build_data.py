import glob
import json
import os
import re
from datetime import datetime, timezone

# Personal HR baselines (220 - 23 = 197; overnight Oura RHR ~50)
MAX_HR = 197
RESTING_HR = 50.0
RUN_TYPES = {"outdoor_run", "indoor_run", "running", "treadmill_running", "trail_running"}


def parse_iso(ts):
    if not ts or not isinstance(ts, str):
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def get_zone(bpm, rhr):
    pct = (bpm - rhr) / max(MAX_HR - rhr, 1)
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
    activities = []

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

            w_type = (w.get("type") or w.get("activity") or "unknown").lower()
            is_run = w_type in RUN_TYPES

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

            run_hr = [(ts, bpm) for dt, ts, bpm in all_hr if start_dt <= dt <= end_dt]
            bpms = [bpm for _, bpm in run_hr]

            avg_hr = round(sum(bpms) / len(bpms), 1) if bpms else None
            max_hr = round(max(bpms)) if bpms else None

            # %HRR (Karvonen) cardio zones
            zones = {"z1": 0.0, "z2": 0.0, "z3": 0.0, "z4": 0.0, "z5": 0.0}
            if bpms:
                counts = {"z0": 0, "z1": 0, "z2": 0, "z3": 0, "z4": 0, "z5": 0}
                for b in bpms:
                    counts[get_zone(b, RESTING_HR)] += 1
                total = len(bpms)
                for z in zones:
                    zones[z] = round((counts[z] / total) * duration_min, 1)

            # Skip non-run activities that have no Zone 1+ time
            if not is_run and sum(zones.values()) == 0:
                continue

            # Running-only metrics
            miles = 0.0
            pace_min_per_mile = None
            vo2max = None
            hr_drift_pct = None

            if is_run:
                distance_m = w.get("distance_meters") or ((w.get("distance_km") or 0) * 1000.0)
                miles = distance_m / 1609.344
                pace_min_per_mile = round(duration_min / miles, 2) if miles > 0 else None

                # Effective VO2max: ACSM O2 cost + Swain & Leutholtz (1997) %HRR = %VO2R
                if miles >= 0.5 and duration_min >= 8 and avg_hr and avg_hr > RESTING_HR + 15:
                    v_mpm = distance_m / duration_min
                    vo2 = 3.5 + 0.2 * v_mpm
                    pct_hrr = (avg_hr - RESTING_HR) / (MAX_HR - RESTING_HR)
                    if 0.25 <= pct_hrr <= 1.05:
                        vo2max = round(3.5 + (vo2 - 3.5) / pct_hrr, 1)

                # Cardiac drift (2nd half vs 1st half HR after initial 15% warm-up)
                if len(bpms) >= 12 and duration_min >= 15:
                    trimmed = bpms[int(len(bpms) * 0.15):]
                    mid = len(trimmed) // 2
                    if mid >= 4:
                        h1 = sum(trimmed[:mid]) / mid
                        h2 = sum(trimmed[mid:]) / (len(trimmed) - mid)
                        if h1 > 0:
                            hr_drift_pct = round(((h2 - h1) / h1) * 100, 1)

            step = max(1, len(run_hr) // 120)
            hr_series = [{"t": ts, "bpm": round(bpm)} for ts, bpm in run_hr[::step]]

            activities.append({
                "id": wid,
                "day": day,
                "start_datetime": start_str,
                "activity": w_type,
                "is_run": is_run,
                "label": w_type.replace("_", " ").title(),
                "miles": round(miles, 2),
                "duration_min": round(duration_min, 1),
                "pace_min_per_mile": pace_min_per_mile,
                "calories": round(w.get("active_energy_kcal") or 0),
                "avg_hr": avg_hr,
                "max_hr": max_hr,
                "rhr_used": RESTING_HR,
                "vo2max": vo2max,
                "efficiency": vo2max,
                "hr_drift_pct": hr_drift_pct,
                "zones": zones,
                "hr_series": hr_series,
            })

    activities.sort(key=lambda r: r["start_datetime"])

    with open("data.json", "w", encoding="utf-8") as f:
        json.dump({
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "max_hr_setting": MAX_HR,
            "rhr_setting": RESTING_HR,
            "runs": activities,
        }, f, indent=2)

    run_count = sum(1 for a in activities if a["is_run"])
    print(f"Built data.json with {len(activities)} activities ({run_count} runs) from {len(day_folders)} day folders.")


if __name__ == "__main__":
    main()
