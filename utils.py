
import json, os, random, string, csv, shutil, bcrypt
from datetime import datetime, timedelta
from cryptography.fernet import Fernet
from database import list_users as db_list_users, replace_users as db_replace_users, get_user as db_get_user, create_user as db_create_user, delete_user as db_delete_user

def load_users():
    return db_list_users()

def save_users(users):
    db_replace_users(users)

def hash_password(password):
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()

def verify_password(password, hashed):
    return bcrypt.checkpw(password.encode(), hashed.encode())

def generate_code():
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))

def load_classes():
    path = "data/classes.json"
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump({}, f)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def save_classes(classes):
    with open("data/classes.json", "w", encoding="utf-8") as f:
        json.dump(classes, f, indent=2, ensure_ascii=False)

def load_exams():
    path = "data/exams.json"
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump({}, f)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def save_exams(exams):
    with open("data/exams.json", "w", encoding="utf-8") as f:
        json.dump(exams, f, indent=2, ensure_ascii=False)

def load_work_schedules():
    path = "data/work_schedules.json"
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump({}, f)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def save_work_schedules(schedules):
    with open("data/work_schedules.json", "w", encoding="utf-8") as f:
        json.dump(schedules, f, indent=2, ensure_ascii=False)

def save_work_schedule_from_csv(username, csv_path):
    schedules = load_work_schedules()
    user_items = []
    with open(csv_path, 'r', encoding='utf-8') as f:
        reader = csv.reader(f)
        next(reader, None)
        for row in reader:
            if len(row) >= 3:
                user_items.append({"start": row[0].strip(), "end": row[1].strip(), "title": row[2].strip()})
            elif len(row) >= 2:
                user_items.append({"start": row[0].strip(), "end": row[1].strip(), "title": "Task"})
    schedules[username] = user_items
    save_work_schedules(schedules)
    return len(user_items)

def load_settings():
    path = "data/settings.json"
    if not os.path.exists(path):
        default = {
            "theme": "dark",
            "encryption_password": "default123",  # deprecated, now using key file
            "focus_apps": [],
            "admin_password": hash_password("admin123"),
            "site_filter_enabled": False,
            "blocked_domains": ["instagram.com", "twitter.com", "youtube.com", "tiktok.com", "facebook.com"],
            "auto_theme": True,
            "camera_source": 0,
            "alert_sound_enabled": True,
            "alert_sound_type": "beep1",
            "default_report_format": "pdf",
            "user_thresholds": {
                "ear_threshold": 0.20,
                "ear_history": []
            }
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(default, f)
        return default
    with open(path, "r", encoding="utf-8") as f:
        settings = json.load(f)
        if "blocked_domains" not in settings:
            settings["blocked_domains"] = ["instagram.com", "twitter.com", "youtube.com", "tiktok.com", "facebook.com"]
        if "site_filter_enabled" not in settings:
            settings["site_filter_enabled"] = False
        if "admin_password" not in settings:
            settings["admin_password"] = hash_password("admin123")
        if "focus_apps" not in settings:
            settings["focus_apps"] = []
        if "encryption_password" not in settings:
            settings["encryption_password"] = "default123"
        if "theme" not in settings:
            settings["theme"] = "dark"
        if "auto_theme" not in settings:
            settings["auto_theme"] = True
        if "camera_source" not in settings:
            settings["camera_source"] = 0
        if "alert_sound_enabled" not in settings:
            settings["alert_sound_enabled"] = True
        if "alert_sound_type" not in settings:
            settings["alert_sound_type"] = "beep1"
        if "default_report_format" not in settings:
            settings["default_report_format"] = "pdf"
        if "user_thresholds" not in settings:
            settings["user_thresholds"] = {"ear_threshold": 0.20, "ear_history": []}
        save_settings(settings)
        return settings

def save_settings(settings):
    with open("data/settings.json", "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)

def archive_old_data():
    now = datetime.now()
    cutoff = now - timedelta(hours=24)
    for folder in ["logs", "videos"]:
        if not os.path.exists(folder):
            continue
        for f in os.listdir(folder):
            path = os.path.join(folder, f)
            try:
                mtime = datetime.fromtimestamp(os.path.getmtime(path))
                if mtime < cutoff:
                    date_str = mtime.strftime("%Y-%m-%d")
                    archive_dir = os.path.join("archive", date_str, folder)
                    os.makedirs(archive_dir, exist_ok=True)
                    shutil.move(path, os.path.join(archive_dir, f))
            except:
                pass

def reset_all_data():
    folders = ["logs", "videos", "supervisor_videos", "reports", "archive", "data/ml_data"]
    for folder in folders:
        if os.path.exists(folder):
            shutil.rmtree(folder)
        os.makedirs(folder, exist_ok=True)
    if os.path.exists("cheating_log.txt"):
        os.remove("cheating_log.txt")

def is_night_time():
    now = datetime.now()
    hour = now.hour
    return hour < 6 or hour > 18

def get_suggested_theme():
    return "dark" if is_night_time() else "light"

def enable_site_filter(blocked_domains):
    hosts_path = r"C:\Windows\System32\drivers\etc\hosts"
    if not os.access(hosts_path, os.W_OK):
        return False, "Access denied. Run as Administrator."
    try:
        with open(hosts_path, "r+", encoding="utf-8") as f:
            content = f.read()
            lines = content.splitlines()
            new_lines = []
            skip = False
            for line in lines:
                if line.startswith("# SyncMind Filter"):
                    skip = True
                    continue
                if skip and not line.strip():
                    skip = False
                    continue
                if not skip:
                    new_lines.append(line)
            f.seek(0)
            f.truncate()
            f.write("\n".join(new_lines))
            f.write("\n# SyncMind Filter - Blocked domains\n")
            for domain in blocked_domains:
                f.write(f"127.0.0.1 {domain}\n")
                f.write(f"127.0.0.1 www.{domain}\n")
        return True, "Site filter enabled."
    except Exception as e:
        return False, f"Error: {str(e)}"

def disable_site_filter():
    hosts_path = r"C:\Windows\System32\drivers\etc\hosts"
    if not os.access(hosts_path, os.W_OK):
        return False, "Access denied. Run as Administrator."
    try:
        with open(hosts_path, "r+", encoding="utf-8") as f:
            lines = f.readlines()
            new_lines = []
            skip = False
            for line in lines:
                if line.startswith("# SyncMind Filter"):
                    skip = True
                    continue
                if skip and not line.strip():
                    skip = False
                    continue
                if not skip:
                    new_lines.append(line)
            f.seek(0)
            f.truncate()
            f.writelines(new_lines)
        return True, "Site filter disabled."
    except Exception as e:
        return False, f"Error: {str(e)}"

def add_user_by_admin(username, password, roles):
    users = load_users()
    if username in users:
        return False, "Username already exists"
    hashed = hash_password(password)
    users[username] = {
        "password": hashed,
        "roles": roles,
        "classes": [],
        "exams": []
    }
    save_users(users)
    return True, f"User '{username}' added successfully."

def delete_user_by_admin(username):
    users = load_users()
    if username not in users:
        return False, "User not found"
    if username == "admin" or username == "superadmin":
        return False, "Cannot delete this user"
    del users[username]
    save_users(users)
    return True, f"User '{username}' deleted successfully."

def load_invitations():
    path = "data/invitations.json"
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump({}, f)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def save_invitations(invitations):
    with open("data/invitations.json", "w", encoding="utf-8") as f:
        json.dump(invitations, f, indent=2, ensure_ascii=False)

def generate_invitation_code(role="desk_employee"):
    code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=8))
    invitations = load_invitations()
    invitations[code] = {
        "role": role,
        "used": False,
        "created_by": None,
        "created_at": datetime.now().isoformat()
    }
    save_invitations(invitations)
    return code

def use_invitation_code(code, username):
    invitations = load_invitations()
    if code not in invitations:
        return False, "Invalid invitation code"
    if invitations[code]["used"]:
        return False, "Invitation code already used"
    role = invitations[code]["role"]
    invitations[code]["used"] = True
    invitations[code]["used_by"] = username
    save_invitations(invitations)
    return True, role

def load_teams():
    path = "data/teams.json"
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump({}, f)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def save_teams(teams):
    with open("data/teams.json", "w", encoding="utf-8") as f:
        json.dump(teams, f, indent=2, ensure_ascii=False)

def generate_team_code(manager_username):
    code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=8))
    teams = load_teams()
    teams[code] = {
        "manager": manager_username,
        "name": f"Team of {manager_username}",
        "members": []
    }
    save_teams(teams)
    return code

def get_team_by_code(code):
    teams = load_teams()
    return teams.get(code, None)

def add_member_to_team(code, employee_username):
    teams = load_teams()
    if code in teams:
        if employee_username not in teams[code]["members"]:
            teams[code]["members"].append(employee_username)
            save_teams(teams)
            users = load_users()
            if employee_username in users:
                users[employee_username]["managed_by"] = teams[code]["manager"]
                save_users(users)
            return True
    return False

def get_employees_of_manager(manager_username):
    teams = load_teams()
    employees = []
    for code, data in teams.items():
        if data["manager"] == manager_username:
            employees.extend(data["members"])
    return list(set(employees))
