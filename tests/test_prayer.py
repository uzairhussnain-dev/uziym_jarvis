from datetime import date

import daily_info as D


def test_lahore_matches_aladhan(monkeypatch):
    for k, v in dict(CITY="Lahore", CITY_LAT="31.5204", CITY_LON="74.3587", CITY_TZ="Asia/Karachi",
                     PRAYER_METHOD="karachi", PRAYER_ASR="hanafi", PRAYER_ADJUST="").items():
        monkeypatch.setenv(k, v)
    t = {k: v.strftime("%H:%M") for k, v in D.prayer_times_for(date(2026, 11, 30)).items()}
    # reference: api.aladhan.com timingsByCity Lahore, method=1 school=1, 30 Nov 2026
    assert t == {"fajr": "05:17", "sunrise": "06:43", "dhuhr": "11:51", "asr": "15:22",
                 "maghrib": "16:59", "isha": "18:25"}
