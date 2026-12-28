"""One-second confirmed payload samples. Preserve idle intervals and the raw totals."""

from statistics import mean, pstdev


def consistent(samples):
    return len(samples) >= 3 and min(samples) > 0 and pstdev(samples) <= .20 * mean(samples)


class Samples:
    def __init__(self, window):
        self.window = window
        self.extra = min(5, max(1, window // 3))
        self.bins = [0] * (window + self.extra)
        self.total = self.count = 0

    def add(self, size, elapsed, chunks):
        self.total += size
        self.count += 1
        if not isinstance(chunks, dict):
            chunks = {int(elapsed): size}
        for second, n in chunks.items():
            if 0 <= second < len(self.bins):
                self.bins[second] += n

    def extend(self):
        return not consistent(self.bins[1:self.window])

    def summary(self, elapsed, attempted, limit, interrupted):
        full = self.bins[:min(int(elapsed), limit)]
        inside = sum(full)
        enough = self.count >= 8 and self.total * 10 >= attempted * 9
        if interrupted and not enough:
            raise interrupted
        if not self.total or elapsed <= 0:
            raise ValueError("No data")
        late = elapsed >= limit + 2 and enough and inside * 10 >= attempted * 9
        size, seconds = (inside, limit) if late else (self.total, elapsed)
        # Discard neither troughs nor individual slow seconds. Only use the
        # whole post-ramp interval when representative of the end-to-end rate.
        steady = full[1:]
        stable = consistent(steady)
        if stable and not interrupted and not late:
            ratio = mean(steady) * seconds / size
            if .9 <= ratio <= 1.1:
                size, seconds = sum(steady), len(steady)
            else:
                stable = False
        quality = ("degraded" if interrupted or late else "short" if len(steady) < 3
                   else "stable" if stable else "variable")
        return {
            "bytes": self.total,
            "seconds": round(elapsed, 3),
            "measured_bytes": size,
            "measured_seconds": round(seconds, 3),
            "intervals_mbps": [round(n * 8 / 1e6, 3) for n in full],
            "degraded": quality == "degraded",
            "quality": quality,
            "extension_seconds": limit - self.window,
        }, round(size * 8 / seconds / 1e6, 2)
