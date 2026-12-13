"""Plot battery percentage and voltage from record_battery.py CSV."""
import argparse
import csv
from datetime import datetime
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    runtime = Path(__file__).resolve().parents[1] / 'runtime'
    parser.add_argument('--input', type=Path, default=runtime / 'battery.csv')
    parser.add_argument('--output', type=Path, default=runtime / 'battery-chart.png')
    parser.add_argument('--show', action='store_true')
    args = parser.parse_args()
    with args.input.open(encoding='utf-8-sig', newline='') as source:
        rows = list(csv.DictReader(source))
    if len(rows) < 2:
        parser.error('At least two battery samples are required')
    rows.sort(key=lambda row: datetime.fromisoformat(row['received_utc']))
    dates = [datetime.fromisoformat(row['received_utc']) for row in rows]
    hours = [(date - dates[0]).total_seconds() / 3600 for date in dates]
    if hours[-1] <= 0:
        parser.error('Samples must have different timestamps')
    percent = [float(row['battery_percent']) for row in rows]
    volts = [float(row['battery_mv']) / 1000 for row in rows]
    import matplotlib
    if not args.show:
        matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    figure, axes = plt.subplots(2, 1, figsize=(11, 7), sharex=True)
    # Split reconnects and gaps instead of drawing continuous discharge across them.
    segments, segment = [], []
    for i, row in enumerate(rows):
        if segment and (row['epoch'] != rows[i-1]['epoch'] or
                        (dates[i] - dates[i-1]).total_seconds() > 30):
            segments.append(segment)
            segment = []
        segment.append(i)
    segments.append(segment)
    for indices in segments:
        x = [hours[i] for i in indices]
        axes[0].plot(x, [percent[i] for i in indices], '.-', color='tab:blue', markersize=3)
        axes[1].plot(x, [volts[i] for i in indices], '.-', color='tab:orange', markersize=3)
    drop = percent[0] - percent[-1]
    figure.suptitle(f'ECG-Monitor battery | Net decrease: {drop:.1f} percentage points\n'
                   f'Average over elapsed time: {drop / hours[-1]:.2f} points/hour')
    axes[0].set(ylabel='Battery (%)', ylim=(0, 100))
    axes[1].set(ylabel='Voltage (V)', xlabel='Elapsed time (hours)')
    for axis in axes:
        axis.grid(True, alpha=0.3)
    figure.text(0.5, 0.015, 'Voltage-based estimate; charging state unknown. Gaps >30s/reconnects split lines.',
                ha='center', fontsize=9)
    figure.tight_layout(rect=(0, 0.04, 1, 0.94))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(args.output, dpi=160)
    print(f'Saved {args.output}')
    if args.show:
        plt.show()
    plt.close(figure)


if __name__ == '__main__':
    main()
