
SUPERVISOR_ROLES = ["teacher", "manager", "home"]
USER_ROLES = ["driver", "desk_employee", "student_exam", "student_class", "normal", "home"]

ROLE_FEATURES = {
    "home": {
        "display": "خانه (داشبورد کلی)",
        "sidebar_items": ["dashboard", "settings"]
    },
    "teacher": {
        "display": "معلم",
        "can_create_class": True,
        "can_create_exam": True,
        "can_monitor": ["student_exam", "student_class"],
        "sidebar_items": ["dashboard", "classes", "exams", "videos", "reports", "settings"]
    },
    "manager": {
        "display": "مدیر",
        "can_monitor": ["desk_employee"],
        "sidebar_items": ["dashboard", "employees", "reports", "settings"]
    },
    "driver": {
        "display": "راننده",
        "mode": "always_on",
        "alert": "sound_only",
        "sidebar_items": ["camera", "videos", "advice", "focus_mode", "settings"]
    },
    "desk_employee": {
        "display": "کارمند پشت میز",
        "mode": "sampling",
        "alert": "notification",
        "sidebar_items": ["camera", "stats", "advice", "focus_mode", "schedule", "settings"]
    },
    "student_exam": {
        "display": "دانش‌آموز (امتحان)",
        "mode": "always_on",
        "alert": "silent_log",
        "sidebar_items": ["exam_join", "camera", "my_videos", "settings"]
    },
    "student_class": {
        "display": "دانش‌آموز (کلاس)",
        "mode": "sampling",
        "alert": "silent_log",
        "sidebar_items": ["class_join", "camera", "stats", "settings"]
    },
    "normal": {
        "display": "فرد عادی",
        "mode": "sampling",
        "alert": "suggestion",
        "sidebar_items": ["camera", "schedule", "advice", "focus_mode", "settings"]
    }
}

SAMPLING_CONFIG = {
    "interval_minutes": 10,
    "duration_seconds": 30
}
