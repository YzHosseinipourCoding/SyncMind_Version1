import cv2
import dlib
import numpy as np
from scipy.spatial import distance as dist
import math
import os
import csv
import time
from collections import Counter, deque
from datetime import datetime, timedelta
import winsound
import threading
import traceback
import json
import sys
import joblib
import pandas as pd
from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
from utils import load_settings, save_settings

def resource_path(relative_path):
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)

class FatigueMonitor:
    def __init__(self, model_path="shape_predictor_68_face_landmarks.dat"):
        full_path = resource_path(model_path)
        if not os.path.exists(full_path):
            raise FileNotFoundError(f"Model {full_path} not found.")
        self.detector = dlib.get_frontal_face_detector()
        self.predictor = dlib.shape_predictor(full_path)
        
        self.LEFT_EYE_INDICES = list(range(36, 42))
        self.RIGHT_EYE_INDICES = list(range(42, 48))
        self.MOUTH_INDICES = list(range(48, 68))
        
        self.EAR_THRESHOLD = 0.20
        self.MAR_THRESHOLD = 0.6
        self.BLINK_DURATION_THRESHOLD = 0.3
        self.EAR_CONSECUTIVE_FRAMES = 8
        self.IRIS_DEVIATION_FACTOR = 0.10
        self.HEAD_POSE_PITCH_THRESHOLD = 20
        self.HEAD_POSE_YAW_THRESHOLD = 25
        self.HEAD_DROP_PITCH_THRESHOLD = -25
        
        self.PERCLOS_WINDOW_SEC = 60
        self.perclos_frames = deque()
        
        self.GAZE_HISTORY_LEN = 5
        self.gaze_history = deque(maxlen=self.GAZE_HISTORY_LEN)
        self.EAR_SMOOTHING_LEN = 5
        self.ear_history = deque(maxlen=self.EAR_SMOOTHING_LEN)
        
        self.total_long_blinks = 0
        self.is_blinking = False
        self.blink_start_frame_time = 0
        self.ear_consecutive_frames = 0
        
        self.recording = False
        self.video_writer = None
        self.recording_start_time = 0
        self.RECORD_DURATION = 10
        self.current_video_file = ""
        
        self.plot_ear = deque(maxlen=200)
        self.plot_perclos = deque(maxlen=200)
        
        self.calibrated_ear = None
        self.calibration_frames = 0
        self.CALIBRATION_FRAMES_NEEDED = 50
        
        os.makedirs("logs", exist_ok=True)
        self.log_file = f"logs/focus_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        with open(self.log_file, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(["Time", "Status", "Gaze_Direction", "Head_Pitch", "Head_Yaw",
                             "EAR", "PERCLOS", "Long_Blinks_Total", "Head_Drop"])
        
        self.role_category = "user"
        self.role_name = "normal"
        self.monitor_mode = "sampling"
        self.alert_type = "suggestion"
        self.alert_enabled = True
        self.username = "unknown"
        
        self.metrics_history = []
        self.last_save_time = time.time()
        self.start_time = time.time()
        self.video_callback = None
        self.fatigue_callback = None
        self.last_poll_time = 0
        
        # AI Model for focus classification
        self.model = None
        self.feature_file = "data/ml_data/features.csv"
        os.makedirs("data/ml_data", exist_ok=True)
        if not os.path.exists(self.feature_file):
            with open(self.feature_file, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(["ear", "mar", "head_pitch", "blink_rate", "yawn_count", "focus"])
        if os.path.exists("data/ml_data/focus_model.pkl"):
            try:
                self.model = joblib.load("data/ml_data/focus_model.pkl")
            except:
                pass
        
        # Forecast data buffer
        self.forecast_buffer = deque(maxlen=60)
        self.forecast_model = None
        if os.path.exists("data/ml_data/forecast_model.pkl"):
            try:
                self.forecast_model = joblib.load("data/ml_data/forecast_model.pkl")
            except:
                pass
    
    def set_username(self, username):
        self.username = username
    
    def set_fatigue_callback(self, callback):
        self.fatigue_callback = callback
    
    def set_video_callback(self, callback):
        self.video_callback = callback
    
    def set_alert_enabled(self, enabled, alert_type="beep"):
        self.alert_enabled = enabled
        self.alert_type = alert_type
    
    def set_user_role(self, role_category, role_name):
        self.role_category = role_category
        self.role_name = role_name
        from user_config import ROLE_FEATURES
        if role_category == "user":
            cfg = ROLE_FEATURES.get(role_name, {})
            self.monitor_mode = cfg.get("mode", "sampling")
            self.alert_type = cfg.get("alert", "suggestion")
        else:
            self.monitor_mode = "supervisor"
            self.alert_type = "report"
    
    def learn_user_threshold(self, ear_value, user_tired):
        settings = load_settings()
        thresholds = settings.get("user_thresholds", {})
        hist = thresholds.get("ear_history", [])
        hist.append(ear_value)
        if len(hist) > 50:
            hist = hist[-50:]
        thresholds["ear_history"] = hist
        if user_tired and len(hist) > 10:
            avg_tired = sum(hist[-10:]) / 10
            thresholds["ear_threshold"] = avg_tired * 0.9
        else:
            if len(hist) > 10:
                avg = np.mean(hist)
                std = np.std(hist)
                thresholds["ear_threshold"] = avg - 0.5 * std
                if thresholds["ear_threshold"] < 0.1:
                    thresholds["ear_threshold"] = 0.15
        settings["user_thresholds"] = thresholds
        save_settings(settings)
        self.EAR_THRESHOLD = thresholds.get("ear_threshold", 0.20)
    
    def update_daily_stats(self, perclos):
        if self.username == "unknown":
            return
        now = datetime.now()
        hour = now.hour
        day_key = now.strftime("%Y-%m-%d")
        stats_path = "data/daily_stats.json"
        if os.path.exists(stats_path):
            with open(stats_path, 'r') as f:
                stats = json.load(f)
        else:
            stats = {}
        if self.username not in stats:
            stats[self.username] = {}
        if day_key not in stats[self.username]:
            stats[self.username][day_key] = {}
        if hour not in stats[self.username][day_key]:
            stats[self.username][day_key][hour] = []
        stats[self.username][day_key][hour].append(perclos)
        if len(stats[self.username][day_key][hour]) > 10:
            stats[self.username][day_key][hour] = stats[self.username][day_key][hour][-10:]
        with open(stats_path, 'w') as f:
            json.dump(stats, f, indent=2)

    def predict_fatigue_today(self):
        if self.username == "unknown":
            return None
        stats_path = "data/daily_stats.json"
        if not os.path.exists(stats_path):
            return None
        with open(stats_path, 'r') as f:
            stats = json.load(f)
        if self.username not in stats:
            return None
        now = datetime.now()
        current_hour = now.hour
        hourly_avg = {}
        for day_key, hours in stats[self.username].items():
            day_date = datetime.strptime(day_key, "%Y-%m-%d")
            if day_date.date() >= now.date():
                continue
            for hour, vals in hours.items():
                hour = int(hour)
                if hour > current_hour:
                    if hour not in hourly_avg:
                        hourly_avg[hour] = []
                    hourly_avg[hour].extend(vals)
        prediction = {}
        for hour, vals in hourly_avg.items():
            if vals:
                prediction[hour] = sum(vals) / len(vals)
        return prediction
    
    def update_forecast_data(self, focus_score):
        now = datetime.now()
        minute_key = now.strftime("%Y-%m-%d %H:%M")
        self.forecast_buffer.append((minute_key, focus_score))
        if len(self.forecast_buffer) % 10 == 0:
            self._save_forecast_data()
    
    def _save_forecast_data(self):
        path = "data/ml_data/forecast.csv"
        write_header = not os.path.exists(path)
        with open(path, 'a', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            if write_header:
                writer.writerow(["timestamp", "hour", "day_of_week", "focus"])
            for ts, focus in self.forecast_buffer:
                dt = datetime.strptime(ts, "%Y-%m-%d %H:%M")
                writer.writerow([ts, dt.hour, dt.weekday(), focus])
    
    def predict_focus_forecast(self, minutes_ahead=30):
        if not self.forecast_model or len(self.forecast_buffer) < 30:
            return None
        last_focus = self.forecast_buffer[-1][1]
        now = datetime.now()
        hour = now.hour
        dow = now.weekday()
        X = np.array([[hour, dow, last_focus]]).reshape(1, -1)
        try:
            pred = self.forecast_model.predict(X)[0]
            return pred
        except:
            return None
    
    def beep_alert(self):
        if not self.alert_enabled:
            return
        alert_type = self.alert_type
        settings = load_settings()
        custom_enabled = settings.get("custom_sound_enabled", False)
        custom_path = settings.get("custom_sound_path", "")
        if custom_enabled and custom_path and os.path.exists(custom_path) and custom_path.lower().endswith('.wav'):
            def play_custom():
                winsound.PlaySound(custom_path, winsound.SND_FILENAME | winsound.SND_ASYNC)
            threading.Thread(target=play_custom, daemon=True).start()
            return
        def play():
            if alert_type == 'beep1':
                winsound.Beep(800, 300)
            elif alert_type == 'beep2':
                winsound.Beep(1200, 200)
                time.sleep(0.1)
                winsound.Beep(1000, 200)
            elif alert_type == 'beep3':
                for _ in range(3):
                    winsound.Beep(1500, 100)
                    time.sleep(0.1)
            else:
                winsound.Beep(1000, 200)
        threading.Thread(target=play, daemon=True).start()
    
    # ---------- Helper methods ----------
    def calculate_ear(self, eye_landmarks):
        p0 = (eye_landmarks[0].x, eye_landmarks[0].y)
        p1 = (eye_landmarks[1].x, eye_landmarks[1].y)
        p2 = (eye_landmarks[2].x, eye_landmarks[2].y)
        p3 = (eye_landmarks[3].x, eye_landmarks[3].y)
        p4 = (eye_landmarks[4].x, eye_landmarks[4].y)
        p5 = (eye_landmarks[5].x, eye_landmarks[5].y)
        A = dist.euclidean(p1, p5)
        B = dist.euclidean(p2, p4)
        C = dist.euclidean(p0, p3)
        if C == 0: return 0
        return (A + B) / (2.0 * C)
    
    def calculate_mar(self, mouth_landmarks):
        if len(mouth_landmarks) < 20:
            return 0
        vertical = dist.euclidean((mouth_landmarks[3].x, mouth_landmarks[3].y),
                                  (mouth_landmarks[9].x, mouth_landmarks[9].y))
        horizontal = dist.euclidean((mouth_landmarks[0].x, mouth_landmarks[0].y),
                                    (mouth_landmarks[6].x, mouth_landmarks[6].y))
        if horizontal == 0: return 0
        return vertical / horizontal
    
    def get_eye_ROI_and_center(self, frame_gray, eye_landmarks, padding=0.4):
        pts = np.array([(p.x, p.y) for p in eye_landmarks], dtype=np.int32)
        min_x, min_y = np.min(pts, axis=0)
        max_x, max_y = np.max(pts, axis=0)
        center = ((min_x+max_x)//2, (min_y+max_y)//2)
        radius = dist.euclidean((eye_landmarks[0].x, eye_landmarks[0].y),
                                (eye_landmarks[3].x, eye_landmarks[3].y)) / 2.0
        w = int((max_x-min_x)*(1+padding))
        h = int((max_y-min_y)*(1+padding))
        x1 = max(0, center[0] - w//2)
        y1 = max(0, center[1] - h//2)
        x2 = min(frame_gray.shape[1], x1+w)
        y2 = min(frame_gray.shape[0], y1+h)
        roi = frame_gray[y1:y2, x1:x2]
        return roi, center, radius, (x1, y1)
    
    def find_iris_center(self, roi_gray):
        if roi_gray.size == 0:
            return None, None
        blurred = cv2.GaussianBlur(roi_gray, (5,5), 0)
        thresh = cv2.adaptiveThreshold(blurred, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                       cv2.THRESH_BINARY_INV, 11, 2)
        kernel = np.ones((3,3), np.uint8)
        thresh = cv2.morphologyEx(thresh, cv2.MORPH_OPEN, kernel, iterations=1)
        thresh = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, kernel, iterations=2)
        contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return None, None
        largest = max(contours, key=cv2.contourArea)
        area = cv2.contourArea(largest)
        if area < 5:
            return None, None
        M = cv2.moments(largest)
        if M["m00"] == 0:
            return None, None
        cx = int(M["m10"] / M["m00"])
        cy = int(M["m01"] / M["m00"])
        radius = int(np.sqrt(area / np.pi))
        return (cx, cy), radius
    
    def calculate_head_pose(self, landmarks, frame_shape):
        h, w = frame_shape[:2]
        focal = w
        center = (w/2, h/2)
        cam_mat = np.array([[focal, 0, center[0]], [0, focal, center[1]], [0,0,1]], dtype="double")
        dist_coeffs = np.zeros((4,1))
        img_pts = np.array([
            (landmarks.part(30).x, landmarks.part(30).y),
            (landmarks.part(8).x, landmarks.part(8).y),
            (landmarks.part(36).x, landmarks.part(36).y),
            (landmarks.part(45).x, landmarks.part(45).y),
            (landmarks.part(48).x, landmarks.part(48).y),
            (landmarks.part(54).x, landmarks.part(54).y)
        ], dtype="double")
        model_pts = np.array([
            (0.0,0.0,0.0), (0.0,-330.0,-65.0), (-225.0,170.0,-135.0),
            (225.0,170.0,-135.0), (-150.0,-150.0,-150.0), (150.0,-150.0,-150.0)
        ])
        success, rvec, tvec = cv2.solvePnP(model_pts, img_pts, cam_mat, dist_coeffs, flags=cv2.SOLVEPNP_ITERATIVE)
        rmat, _ = cv2.Rodrigues(rvec)
        sy = math.sqrt(rmat[0,0]*rmat[0,0] + rmat[1,0]*rmat[1,0])
        singular = sy < 1e-6
        if not singular:
            pitch = math.atan2(-rmat[2,0], sy)
            yaw = math.atan2(rmat[1,0], rmat[0,0])
            roll = math.atan2(rmat[2,1], rmat[2,2])
        else:
            pitch = math.atan2(-rmat[2,0], sy)
            yaw = 0
            roll = math.atan2(-rmat[1,2], rmat[1,1])
        return math.degrees(pitch), math.degrees(yaw), math.degrees(roll)
    
    def update_perclos(self, current_time, ear, ear_threshold):
        self.perclos_frames.append((current_time, ear < ear_threshold))
        while self.perclos_frames and (current_time - self.perclos_frames[0][0]) > self.PERCLOS_WINDOW_SEC:
            self.perclos_frames.popleft()
        if len(self.perclos_frames) == 0:
            return 0.0
        closed_count = sum(1 for _, closed in self.perclos_frames if closed)
        return closed_count / len(self.perclos_frames)
    
    def draw_progress_bar(self, img, x, y, width, height, percent, color, label=""):
        percent = max(0, min(1, percent))
        cv2.rectangle(img, (x, y), (x+width, y+height), (50,50,50), -1)
        fill_w = int(width * percent)
        cv2.rectangle(img, (x, y), (x+fill_w, y+height), color, -1)
        cv2.putText(img, label, (x, y-5), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255,255,255), 1)
    
    def start_video_recording(self, frame, timestamp, reason=""):
        if not self.recording:
            os.makedirs("videos", exist_ok=True)
            filename = f"videos/{self.username}_{reason}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.avi"
            fourcc = cv2.VideoWriter_fourcc(*'XVID')
            h, w = frame.shape[:2]
            self.video_writer = cv2.VideoWriter(filename, fourcc, 20.0, (w, h))
            self.recording = True
            self.recording_start_time = timestamp
            self.current_video_file = filename
            if self.video_callback:
                self.video_callback(filename, reason)
    
    def stop_video_recording(self):
        if self.recording and self.video_writer:
            self.video_writer.release()
            self.recording = False
    
    def reset_metrics(self):
        self.total_long_blinks = 0
        self.is_blinking = False
        self.blink_start_frame_time = 0
        self.ear_consecutive_frames = 0
        self.perclos_frames.clear()
        self.gaze_history.clear()
        self.ear_history.clear()
        self.metrics_history.clear()
        self.plot_ear.clear()
        self.plot_perclos.clear()
        self.calibrated_ear = None
        self.calibration_frames = 0
        self.last_save_time = time.time()
        self.start_time = time.time()
        os.makedirs("logs", exist_ok=True)
        self.log_file = f"logs/{self.username}_focus_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        with open(self.log_file, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(["Time", "Status", "Gaze_Direction", "Head_Pitch", "Head_Yaw",
                             "EAR", "PERCLOS", "Long_Blinks_Total", "Head_Drop"])
    
    def analyze_frame(self, frame):
        try:
            frame_time = time.time() - self.start_time
            frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            frame_gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = self.detector(frame_rgb)
            
            status = "Focused"
            gaze_dir = "Center"
            pitch = yaw = roll = 0.0
            ear = 1.0
            mar = 0.0
            perclos = 0.0
            is_yawning = False
            head_drop = False
            eyes_data = {"Left": {}, "Right": {}}
            
            if len(faces) > 0:
                face = faces[0]
                landmarks = self.predictor(frame_rgb, face)
                
                left_eye = [landmarks.part(i) for i in self.LEFT_EYE_INDICES]
                right_eye = [landmarks.part(i) for i in self.RIGHT_EYE_INDICES]
                raw_ear = (self.calculate_ear(left_eye) + self.calculate_ear(right_eye)) / 2.0
                self.ear_history.append(raw_ear)
                ear = sum(self.ear_history) / len(self.ear_history)
                self.plot_ear.append(ear)
                
                if self.calibrated_ear is not None:
                    current_ear_threshold = self.calibrated_ear * 0.7
                else:
                    current_ear_threshold = self.EAR_THRESHOLD
                
                if self.calibrated_ear is None and self.calibration_frames < self.CALIBRATION_FRAMES_NEEDED:
                    self.calibration_frames += 1
                    if self.calibration_frames == 1:
                        self.calibrated_ear = ear
                    else:
                        self.calibrated_ear = (self.calibrated_ear * (self.calibration_frames-1) + ear) / self.calibration_frames
                    cv2.putText(frame, f"Calibrating... {self.calibration_frames}/{self.CALIBRATION_FRAMES_NEEDED}",
                                (10, 250), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255,255,0), 1)
                    current_ear_threshold = self.EAR_THRESHOLD
                else:
                    if self.calibrated_ear is None:
                        self.calibrated_ear = self.EAR_THRESHOLD
                
                if ear < current_ear_threshold:
                    self.ear_consecutive_frames += 1
                    if self.ear_consecutive_frames == 1:
                        self.blink_start_frame_time = frame_time
                    if self.ear_consecutive_frames >= self.EAR_CONSECUTIVE_FRAMES:
                        self.is_blinking = True
                else:
                    if self.is_blinking:
                        duration = frame_time - self.blink_start_frame_time
                        if duration > self.BLINK_DURATION_THRESHOLD:
                            self.total_long_blinks += 1
                            status = "Fatigued (Long Blink)"
                            if self.alert_type in ["beep1","beep2","beep3","sound_only"]:
                                self.beep_alert()
                                self.start_video_recording(frame, frame_time, "long_blink")
                    self.is_blinking = False
                    self.ear_consecutive_frames = 0
                
                perclos = self.update_perclos(frame_time, ear, current_ear_threshold)
                self.plot_perclos.append(perclos)
                self.update_daily_stats(perclos)
                
                if perclos > 0.25:
                    status = "Severe Fatigue"
                    if self.alert_type in ["beep1","beep2","beep3","sound_only"]:
                        self.beep_alert()
                        self.start_video_recording(frame, frame_time, "severe_fatigue")
                    if self.fatigue_callback and frame_time - self.last_poll_time > 60:
                        self.last_poll_time = frame_time
                        self.fatigue_callback(ear)
                
                mouth = [landmarks.part(i) for i in self.MOUTH_INDICES]
                mar = self.calculate_mar(mouth)
                if mar > self.MAR_THRESHOLD:
                    is_yawning = True
                    status = "Yawning"
                
                gaze_vectors = []
                for idx, eye_name, indices in [(0,"Left",self.LEFT_EYE_INDICES), (1,"Right",self.RIGHT_EYE_INDICES)]:
                    eye_pts = [landmarks.part(i) for i in indices]
                    roi, center, radius, offset = self.get_eye_ROI_and_center(frame_gray, eye_pts)
                    iris_center, _ = self.find_iris_center(roi)
                    if iris_center:
                        abs_iris = (iris_center[0]+offset[0], iris_center[1]+offset[1])
                        eyes_data[eye_name] = {"center": center, "iris": abs_iris, "radius": radius}
                        dev = dist.euclidean(abs_iris, center)
                        if dev > radius * self.IRIS_DEVIATION_FACTOR:
                            vec = np.array(abs_iris) - np.array(center)
                            norm = np.linalg.norm(vec)
                            if norm > 0:
                                vec = vec / norm
                                gaze_vectors.append(vec)
                    else:
                        eyes_data[eye_name] = {"center": center, "iris": None, "radius": radius}
                
                if len(gaze_vectors) >= 1:
                    avg_vec = np.mean(gaze_vectors, axis=0)
                    if avg_vec[0] < -0.2:
                        gaze_dir = "Left"
                    elif avg_vec[0] > 0.2:
                        gaze_dir = "Right"
                    elif avg_vec[1] < -0.2:
                        gaze_dir = "Up"
                    elif avg_vec[1] > 0.2:
                        gaze_dir = "Down"
                    else:
                        gaze_dir = "Center"
                    self.gaze_history.append(gaze_dir)
                    if len(self.gaze_history) > 0:
                        gaze_dir = Counter(self.gaze_history).most_common(1)[0][0]
                else:
                    gaze_dir = "Unknown"
                
                pitch, yaw, roll = self.calculate_head_pose(landmarks, frame_gray.shape)
                if pitch < self.HEAD_DROP_PITCH_THRESHOLD:
                    head_drop = True
                    status = "Head Drop (Drowsy)"
                    if self.alert_type in ["beep1","beep2","beep3","sound_only"]:
                        self.beep_alert()
                        self.start_video_recording(frame, frame_time, "head_drop")
                
                if abs(pitch) > self.HEAD_POSE_PITCH_THRESHOLD or abs(yaw) > self.HEAD_POSE_YAW_THRESHOLD:
                    if status == "Focused" or status.startswith("Looking"):
                        status = "Off-Screen"
                        gaze_dir = "N/A"
                        if self.role_name == "student_exam":
                            with open("cheating_log.txt", "a", encoding='utf-8') as cf:
                                cf.write(f"{datetime.now()} - Off-screen detected\n")
                            self.start_video_recording(frame, frame_time, "cheating_offscreen")
                        elif self.role_name == "driver":
                            self.start_video_recording(frame, frame_time, "driver_distraction")
                
                if gaze_dir != "Center" and gaze_dir != "Unknown" and status == "Focused":
                    status = f"Looking {gaze_dir}"
                
                for eye in eyes_data.values():
                    if eye.get("center"):
                        cv2.circle(frame, eye["center"], int(eye["radius"]), (255,0,0), 1)
                    if eye.get("iris"):
                        cv2.circle(frame, eye["iris"], 3, (0,0,255), -1)
                        if eye.get("center"):
                            cv2.line(frame, eye["center"], eye["iris"], (255,255,0), 1)
                
                self.draw_progress_bar(frame, 10, 120, 200, 12, perclos, (0,0,255), f"PERCLOS {perclos:.2f}")
                self.draw_progress_bar(frame, 10, 140, 200, 12, max(0, min(1, (abs(pitch)+abs(yaw))/60)), (0,165,255), "Head Dev")
                self.draw_progress_bar(frame, 10, 160, 200, 12, 1 - ear, (0,255,0), "Eye Closure")
                
                cv2.putText(frame, f"Status: {status}", (10,30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0,255,255), 2)
                cv2.putText(frame, f"Long Blinks: {self.total_long_blinks}", (10,60), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0,255,255), 2)
                cv2.putText(frame, f"Head: P{pitch:.1f} Y{yaw:.1f}", (10,90), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255,0,255), 1)
                cv2.putText(frame, f"EAR:{ear:.2f} MAR:{mar:.2f}", (10,200), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200,200,0), 1)
                if head_drop:
                    cv2.putText(frame, "HEAD DROP!", (10,230), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0,0,255), 2)
                cv2.putText(frame, f"Gaze: {gaze_dir}", (10, 260), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255,255,0), 1)
                
                with open(self.log_file, 'a', newline='', encoding='utf-8') as f:
                    writer = csv.writer(f)
                    writer.writerow([f"{frame_time:.1f}", status, gaze_dir, f"{pitch:.1f}", f"{yaw:.1f}",
                                     f"{ear:.3f}", f"{perclos:.3f}", self.total_long_blinks, head_drop])
                
                # AI Focus Prediction
                blink_rate = self.total_long_blinks * 6
                if self.model:
                    features = [[ear, mar, pitch, blink_rate, is_yawning]]
                    try:
                        focus_prob = self.model.predict_proba(features)[0][1]
                    except:
                        focus_prob = 1 - perclos
                else:
                    focus_prob = 1 - perclos
                
                self.update_forecast_data(focus_prob)
                forecast = self.predict_focus_forecast(30)
                
                metrics = {
                    "status": status,
                    "gaze": gaze_dir,
                    "ear": ear,
                    "perclos": perclos,
                    "head_drop": head_drop,
                    "yawn": is_yawning,
                    "pitch": pitch,
                    "yaw": yaw,
                    "long_blinks": self.total_long_blinks,
                    "focus_prob": focus_prob,
                    "forecast": forecast
                }
            else:
                cv2.putText(frame, "No face detected", (10,30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0,0,255), 2)
                metrics = {
                    "status": "No face",
                    "gaze": "Unknown",
                    "ear": 0,
                    "perclos": 0,
                    "head_drop": False,
                    "yawn": False,
                    "pitch": 0,
                    "yaw": 0,
                    "long_blinks": self.total_long_blinks,
                    "focus_prob": 0,
                    "forecast": None
                }
            
            if self.recording:
                if self.video_writer:
                    self.video_writer.write(frame)
                if frame_time - self.recording_start_time > self.RECORD_DURATION:
                    self.stop_video_recording()
            
            if frame_time - self.last_save_time >= 10:
                self.metrics_history.append({
                    'timestamp': frame_time,
                    'perclos': perclos,
                    'ear': ear,
                    'head_drop': head_drop,
                    'status': status,
                    'focus_prob': metrics.get("focus_prob", 0)
                })
                self.last_save_time = frame_time
            
            return frame, metrics
        
        except Exception as e:
            with open("error_log.txt", "a", encoding='utf-8') as ef:
                ef.write(f"{datetime.now()} - analyze_frame error: {str(e)}\n{traceback.format_exc()}\n")
            metrics = {"status": "Error", "gaze": "Unknown", "ear": 0, "perclos": 0, "head_drop": False, "yawn": False, "pitch": 0, "yaw": 0, "long_blinks": 0, "focus_prob": 0, "forecast": None}
            return frame, metrics
    def suggest_break_times(self):
        """تحلیل داده‌های خستگی و پیشنهاد زمان‌های استراحت بر اساس برنامه کاری فعلی"""
        # 1. بارگیری برنامه کاری کاربر
        from utils import load_work_schedules
        schedules = load_work_schedules()
        user_schedule = schedules.get(self.username, [])
        if not user_schedule:
            return []  # اگر برنامه کاری وجود ندارد، پیشنهادی نمی‌دهیم
        
        # تبدیل برنامه کاری به set از ساعات کاری (شامل همه ساعت‌های بین start و end)
        working_hours = set()
        for item in user_schedule:
            try:
                start_hour = int(item["start"].split(":")[0])
                end_hour = int(item["end"].split(":")[0])
                for h in range(start_hour, end_hour + 1):
                    working_hours.add(h)
            except:
                continue
        
        if not working_hours:
            return []
        
        # 2. بارگیری داده‌های خستگی
        stats_path = "data/daily_stats.json"
        if not os.path.exists(stats_path) or self.username == "unknown":
            return []
        with open(stats_path, 'r') as f:
            stats = json.load(f)
        if self.username not in stats:
            return []
        
        # 3. محاسبه میانگین PERCLOS برای هر ساعت (فقط ساعات کاری)
        hourly_avg = {}
        for day, hours in stats[self.username].items():
            for hour, perclos_list in hours.items():
                hour = int(hour)
                if hour in working_hours:
                    if hour not in hourly_avg:
                        hourly_avg[hour] = []
                    hourly_avg[hour].extend(perclos_list)
        
        if not hourly_avg:
            return []
        
        # محاسبه میانگین
        avg_perclos = {h: sum(vals)/len(vals) for h, vals in hourly_avg.items() if vals}
        
        # 4. پیدا کردن ساعاتی که خستگی زیاد است (>0.25)
        tired_hours = [h for h, perclos in avg_perclos.items() if perclos > 0.25]
        
        # 5. پیشنهاد استراحت 15-30 دقیقه قبل از آن ساعت‌ها (اما همچنان در محدوده کاری)
        suggestions = []
        for h in tired_hours:
            break_start = max(min(h - 1, max(working_hours)), min(working_hours))  # یک ساعت قبل، اما نه خارج از محدوده کاری
            if break_start in working_hours:
                # بررسی نکنیم که قبلاً چنین استراحتی وجود دارد
                existing_breaks = [item for item in user_schedule if "AI Recommended Break" in item.get("title", "")]
                already_exists = any(
                    (int(item["start"].split(":")[0]) == break_start and int(item["end"].split(":")[0]) == h)
                    for item in existing_breaks
                )
                if not already_exists:
                    suggestions.append((break_start, h, f"Take a 10-15 min break between {break_start}:00 and {h}:00 (before high fatigue period)"))
        return suggestions