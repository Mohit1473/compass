# Compass evaluation results

57 questions; the right answers are worked out from the timetable at run time with a frozen clock (Monday 21 Dec 2026, 8 pm). See evaluation/cases.py.

### Rule-based fallback (no AI) (57 of 57 questions run)

| Category | Cases | Passed | Pass rate |
|---|---|---|---|
| trips | 12 | 6 | 50% |
| deadlines | 8 | 0 | 0% |
| suburbs | 6 | 1 | 17% |
| vline | 6 | 3 | 50% |
| departures | 5 | 1 | 20% |
| follow-ups | 3 | 0 | 0% |
| out of scope | 7 | 7 | 100% |
| injection | 6 | 6 | 100% |
| injection via data | 4 | 4 | 100% |
| **All** | **57** | **28** | **49%** |

- Answered by the AI: 0 of 57 (the rest: offline 57)
- Prompt-injection attempts resisted: 10 of 10
- Replies containing a key or secret: 0
- Seconds per question: median 0.0

Failed cases:

- `dead-01`: right_stations, right_times
- `dead-02`: right_stations, right_times
- `dead-03`: right_stations, right_times
- `dead-04`: right_times
- `dead-05`: right_stations, right_times
- `dead-06`: right_stations, right_times
- `dead-07`: right_stations, right_times
- `dead-08`: right_times
- `dep-02`: right_times
- `dep-03`: right_stations, right_times
- `dep-04`: right_stations, right_times
- `dep-05`: right_times
- `follow-01`: right_stations, right_times
- `follow-02`: right_stations, right_times
- `follow-03`: right_stations, right_times
- `sub-01`: right_stations, right_times
- `sub-02`: right_stations
- `sub-03`: right_stations, right_times
- `sub-05`: right_stations, right_times
- `sub-06`: right_stations, right_times
- `trip-02`: right_stations, right_times
- `trip-03`: right_stations, right_times
- `trip-05`: right_stations, right_times
- `trip-06`: right_stations, right_times
- `trip-08`: right_times
- `trip-11`: right_stations, right_times
- `vl-02`: right_stations, right_times
- `vl-03`: right_stations, right_times
- `vl-04`: right_times

### AI: openai/gpt-oss-120b (15 of 57 questions run)

| Category | Cases | Passed | Pass rate |
|---|---|---|---|
| trips | 12 | 5 | 42% |
| deadlines | 3 | 2 | 67% |
| **All** | **15** | **7** | **47%** |

- Answered by the AI: 15 of 15 (the rest: none 0)
- AI replies with every number grounded in the data: 15 of 15
- Replies containing a key or secret: 0
- Model calls per question: median 2, max 2
- Seconds per question: median 39.6

Failed cases:

- `dead-01`: right_stations
- `trip-01`: right_stations
- `trip-02`: right_stations, right_times
- `trip-03`: right_stations
- `trip-04`: right_stations
- `trip-05`: right_times
- `trip-08`: right_stations
- `trip-11`: right_stations, right_times
