"""Calendar context for daily podcast greetings — holidays and weekends."""

from datetime import date

import holidays

# ── Finnish holiday name → Chinese translation
HOLIDAY_ZH: dict[str, str] = {
    "Uudenvuodenpäivä": "元旦",
    "Loppiainen": "主显节",
    "Pitkäperjantai": "耶稣受难日",
    "Pääsiäispäivä": "复活节",
    "2. pääsiäispäivä": "复活节星期一",
    "Vappu": "五一/蒸汽日",
    "Helatorstai": "耶稣升天日",
    "Juhannusaatto": "仲夏节前夜",
    "Juhannuspäivä": "仲夏节",
    "Pyhäinpäivä": "万圣节",
    "Itsenäisyyspäivä": "芬兰独立日",
    "Jouluaatto": "平安夜",
    "Joulupäivä": "圣诞节",
    "Tapaninpäivä": "节礼日",
}


def get_calendar_context(target_date: date) -> str:
    """Return a greeting-context string for the podcast prompt.

    Returns a non-empty instruction when the date is a Finnish public holiday
    or a weekend, so the LLM can craft a natural, contextual greeting.
    Returns empty string for normal weekdays.
    """
    fi_holidays = holidays.Finland(years=target_date.year, language="fi")
    holiday_name = fi_holidays.get(target_date)

    if holiday_name:
        zh_name = HOLIDAY_ZH.get(holiday_name, "")
        label = f"{holiday_name}（{zh_name}）" if zh_name else holiday_name
        return (
            f"今天是芬兰公共假日 {label}。"
            "请在开场或接话时自然地提及这个节日，"
            "让问候带有节日氛围，但不要过度，点到即止。"
        )

    if target_date.weekday() >= 5:
        return (
            "今天是周末。开场或接话时可以带一点轻松的周末氛围，"
            "比如「周末好」或提一句周末的感觉，但点到即止。"
        )

    return ""
