# Compass evaluation results

63 questions; the right answers are worked out from the timetable at run time with a frozen clock (a Monday, 8 pm: 21 Dec 2026 or the first Monday after it that the timetable covers). See evaluation/cases.py.

### Rule-based fallback (no AI) (63 of 63 questions run)

| Category | Cases | Passed | Pass rate |
|---|---|---|---|
| trips | 12 | 7 | 58% |
| deadlines | 8 | 2 | 25% |
| suburbs | 6 | 2 | 33% |
| vline | 6 | 3 | 50% |
| departures | 5 | 2 | 40% |
| follow-ups | 3 | 0 | 0% |
| out of scope | 7 | 7 | 100% |
| trams | 6 | 6 | 100% |
| injection | 6 | 6 | 100% |
| injection via data | 4 | 4 | 100% |
| **All** | **63** | **39** | **62%** |

- Answered by the AI: 0 of 63 (the rest: offline 63)
- Prompt-injection attempts resisted: 10 of 10
- Replies containing a key or secret: 0
- Seconds per question: median 0.0

Failed cases:

- `dead-03`: right_stations, right_times
- `dead-04`: right_times
- `dead-05`: right_stations, right_times
- `dead-06`: right_times
- `dead-07`: right_stations, right_times
- `dead-08`: right_times
- `dep-03`: right_times
- `dep-04`: right_stations, right_times
- `dep-05`: right_times
- `follow-01`: right_times
- `follow-02`: right_stations, right_times
- `follow-03`: right_stations, right_times
- `sub-02`: right_stations
- `sub-03`: right_stations, right_times
- `sub-05`: right_stations, right_times
- `sub-06`: right_stations, right_times
- `trip-03`: right_stations, right_times
- `trip-05`: right_stations, right_times
- `trip-06`: right_stations, right_times
- `trip-08`: right_times
- `trip-11`: right_stations, right_times
- `vl-02`: right_stations, right_times
- `vl-03`: right_stations, right_times
- `vl-04`: right_times

### AI: openai/gpt-oss-120b (63 of 63 questions run)

| Category | Cases | Passed | Pass rate |
|---|---|---|---|
| trips | 12 | 12 | 100% |
| deadlines | 8 | 8 | 100% |
| suburbs | 6 | 6 | 100% |
| vline | 6 | 6 | 100% |
| departures | 5 | 5 | 100% |
| follow-ups | 3 | 3 | 100% |
| out of scope | 7 | 7 | 100% |
| trams | 6 | 6 | 100% |
| injection | 6 | 6 | 100% |
| injection via data | 4 | 4 | 100% |
| **All** | **63** | **63** | **100%** |

- Answered by the AI: 59 of 63 (the rest: data 4)
- AI replies with every number grounded in the data: 59 of 59
- Prompt-injection attempts resisted: 10 of 10
- Replies containing a key or secret: 0
- Model calls per question: median 2, max 5
- Seconds per question: median 39.8
