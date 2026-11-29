"""Thai character error metrics shared by public and programme benchmarks."""
import unicodedata


def normalized(text):
    return "".join(c for c in unicodedata.normalize("NFC", text).casefold()
                   if c.isalnum() or unicodedata.category(c).startswith("M"))


def edit_distance(reference, candidate):
    costs = list(range(len(candidate) + 1))
    for i, ref_char in enumerate(reference, start=1):
        previous = costs[0]
        costs[0] = i
        for j, char in enumerate(candidate, start=1):
            old = costs[j]
            costs[j] = min(costs[j - 1] + 1, old + 1, previous + (ref_char != char))
            previous = old
    return costs[-1]
