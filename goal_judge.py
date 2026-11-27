"""
goal_judge.py  -  Goal / Save referee for the RoboStrike project
=================================================================
The webcam already tells us WHERE the ball is, and the ESP32 already
knows WHERE the goalkeeper is (L / C / R).  This file combines both to
decide what happens when the ball reaches the goal line:

    * GOAL           -> keeper was NOT covering that part of the goal
                        -> team score +1, "GOAL!" shown on screen
    * GOAL STOPPED   -> keeper was covering it (or the ball bounced
                        back / stopped in front of the keeper)
                        -> "GOAL STOPPED!" shown on screen

It also draws the goal line, the scoreboard and the big on-screen message.
"""

from collections import deque

import cv2

# =====================  SETTINGS - tune these for your table  =====================

GOAL_SIDE = "bottom"      # "top" or "bottom": which edge of the camera image the goal is on (camera is mounted on the goal -> bottom)
GOAL_LINE_FRAC = 0.90     # goal line height as a fraction of the frame (0.0 = top edge, 1.0 = bottom edge)
DANGER_FRAC = 0.25        # ball is "shooting" once it is this close to the goal line (fraction of frame height)

APPROACH_PX = 8           # ball must move this many pixels towards the goal (over ~6 frames) to count as a shot
BOUNCE_PX = 25            # ball moving this far back away from the goal = deflected by keeper = SAVED
STALL_PX = 3              # movement smaller than this is treated as "not moving"
STALL_SEC = 1.0           # ball sitting still in front of the goal this long = stopped by the keeper
SERVO_SETTLE_SEC = 0.35   # keeper needs this long after a command to physically reach its position
LOST_TIMEOUT_SEC = 0.6    # ball disappears right at the goal line for this long = it went into the goal
COOLDOWN_SEC = 2.0        # minimum time between two results (stops double counting)
BANNER_SEC = 2.5          # how long GOAL / GOAL STOPPED stays on screen

LINE_THICKNESS = 1        # thickness of the goal line and the left / right zone lines (1 = sharpest)

# ===================================================================================

ZONE_NAMES = {"L": "LEFT", "C": "CENTER", "R": "RIGHT"}


def zone_of(x, width):
    left_line = int(width * 0.45)
    right_line = int(width * 0.55)

    if x < left_line:
        return "L"
    elif x > right_line:
        return "R"
    else:
        return "C"

class GoalJudge:
    def __init__(self):
        self.goal_side = GOAL_SIDE
        self.line_frac = GOAL_LINE_FRAC

        # Score
        self.goals = 0
        self.saves = 0

        # Goalkeeper (ESP32 boots with the servo at 90 degrees = center)
        self.keeper_zone = "C"
        self.keeper_moved_at = -999.0

        # Result shown on screen
        self.last_result = None       # "GOAL" or "STOPPED"
        self.banner_until = 0.0
        self.result_time = -999.0

        # Ball tracking
        self.armed = True             # ready to judge a new shot
        self.history = deque(maxlen=6)
        self.last_seen = 0.0
        self.last_d = None
        self.last_zone = None
        self._reset_shot()

    # ------------------------------------------------------------------
    # Geometry helpers
    # ------------------------------------------------------------------
    def line_y(self, height):
        return int(self.line_frac * height)

    def _danger_px(self, height):
        return DANGER_FRAC * height

    def _dist(self, y, height):
        """Distance to the goal line in pixels.
        > 0  : ball is still on the field
        <= 0 : ball is past the line (inside the goal)"""
        ly = self.line_y(height)
        return (y - ly) if self.goal_side == "top" else (ly - y)

    # ------------------------------------------------------------------
    # Called from ball_detection.py
    # ------------------------------------------------------------------
    def set_keeper(self, zone, now):
        """Call this every time a new command (L / C / R) is sent to the ESP32."""
        if zone != self.keeper_zone:
            self.keeper_zone = zone
            self.keeper_moved_at = now

    def update(self, ball, width, height, now):
        """ball = (x, y) in pixels, or None if the ball was not detected this frame."""
        danger_px = self._danger_px(height)

        if ball is None:
            self._ball_lost(now, danger_px)
            return

        x, y = ball
        d = self._dist(y, height)
        zone = zone_of(x, width)

        prev_d = self.last_d
        self.last_seen = now
        self.last_d = d
        self.last_zone = zone
        self.history.append(d)

        # After a result, wait until the ball is taken back out onto the field
        if not self.armed:
            if d > danger_px and now - self.result_time >= COOLDOWN_SEC:
                self.armed = True
            return

        # 1) Ball crossed the goal line -> GOAL or SAVED depending on the keeper
        crossed = d <= 0 and (self.in_shot or (prev_d is not None and prev_d > 0))
        if crossed:
            self._finish_by_position(zone, now)
            return

        # Waiting for a shot to start: ball enters the shot zone moving towards the goal
        if not self.in_shot:
            full = len(self.history) == self.history.maxlen
            if 0 < d <= danger_px and full and self.history[0] - d >= APPROACH_PX:
                self.in_shot = True
                self.closest = d
                self.stall_ref = d
                self.stall_since = now
            return

        # ---- a shot is in progress ----
        self.closest = min(self.closest, d)

        # 2) Ball bounced back off the keeper -> SAVED
        if d - self.closest >= BOUNCE_PX:
            self._finish(saved=True, now=now)
            return

        # 3) Ball went back out of the shot zone without reaching the goal -> no shot
        if d > danger_px:
            self._reset_shot()
            return

        # 4) Ball stopped moving in front of the goal
        if abs(d - self.stall_ref) >= STALL_PX:
            self.stall_ref = d
            self.stall_since = now
        elif now - self.stall_since >= STALL_SEC:
            if zone == self.keeper_zone and self._keeper_ready(now):
                self._finish(saved=True, now=now)   # keeper is right there and ball is stuck = saved
            else:
                self._reset_shot()                  # ball just stopped by itself, not a shot

    # ------------------------------------------------------------------
    # Internal decisions
    # ------------------------------------------------------------------
    def _keeper_ready(self, now):
        return now - self.keeper_moved_at >= SERVO_SETTLE_SEC

    def _finish_by_position(self, zone, now):
        saved = (zone == self.keeper_zone) and self._keeper_ready(now)
        self._finish(saved, now)

    def _finish(self, saved, now):
        if saved:
            self.saves += 1
            self.last_result = "STOPPED"
            print("GOAL STOPPED! Keeper saved it  | Goals:", self.goals)
        else:
            self.goals += 1
            self.last_result = "GOAL"
            print("GOAL!  Team score:", self.goals)
        self.result_time = now
        self.banner_until = now + BANNER_SEC
        self.armed = False
        self._reset_shot()

    def _ball_lost(self, now, danger_px):
        lost_for = now - self.last_seen
        if lost_for < LOST_TIMEOUT_SEC:
            return

        # Ball vanished right at the goal line during a shot -> it went into the goal area
        if self.in_shot:
            if self.last_d is not None and self.last_d <= danger_px * 0.5:
                self._finish_by_position(self.last_zone, now)
            else:
                self._reset_shot()

        self.history.clear()
        self.last_d = None
        if not self.armed and now - self.result_time >= COOLDOWN_SEC:
            self.armed = True

    def _reset_shot(self):
        self.in_shot = False
        self.closest = None
        self.stall_ref = None
        self.stall_since = None

    # ------------------------------------------------------------------
    # Keyboard controls
    # ------------------------------------------------------------------
    def move_line(self, delta):
        self.line_frac = min(0.95, max(0.05, self.line_frac + delta))

    def flip_side(self):
        self.goal_side = "bottom" if self.goal_side == "top" else "top"
        self.line_frac = 1.0 - self.line_frac
        self._reset_shot()

    def reset_score(self):
        self.goals = 0
        self.saves = 0
        self.last_result = None
        self.banner_until = 0.0
        self._reset_shot()

    # ------------------------------------------------------------------
    # Drawing
    # ------------------------------------------------------------------
    def draw(self, frame, now):
        h, w = frame.shape[:2]
        s = max(w / 640.0, 0.6)          # scale text with the camera resolution
        font = cv2.FONT_HERSHEY_SIMPLEX
        top_goal = self.goal_side == "top"

        # Goal line (yellow) and shot zone (thin line)
        ly = self.line_y(h)
        zone_y = int(ly + self._danger_px(h)) if top_goal else int(ly - self._danger_px(h))
        cv2.line(frame, (0, ly), (w, ly), (0, 255, 255), LINE_THICKNESS)
        cv2.line(frame, (0, zone_y), (w, zone_y), (0, 160, 160), 1)
        label_y = ly + int(22 * s) if top_goal else ly - int(10 * s)
        cv2.putText(frame, "GOAL LINE", (w - int(135 * s), label_y),
                    font, 0.5 * s, (0, 255, 255), 1)

        # Scoreboard (placed on the side away from the goal so it never hides it)
        pw, ph = int(215 * s), int(100 * s)
        px = w - pw - 10
        py = h - ph - 10 if top_goal else 10
        panel = frame.copy()
        cv2.rectangle(panel, (px, py), (px + pw, py + ph), (0, 0, 0), -1)
        cv2.addWeighted(panel, 0.55, frame, 0.45, 0, frame)
        cv2.putText(frame, f"GOALS: {self.goals}", (px + 12, py + int(32 * s)),
                    font, 0.9 * s, (0, 255, 0), 2)
        cv2.putText(frame, f"SAVES: {self.saves}", (px + 12, py + int(62 * s)),
                    font, 0.7 * s, (255, 160, 0), 2)
        cv2.putText(frame, "KEEPER: " + ZONE_NAMES[self.keeper_zone], (px + 12, py + int(88 * s)),
                    font, 0.55 * s, (255, 255, 255), 1)

        # Key hints
        cv2.putText(frame, "q quit | r reset score | w/s move goal line | t flip goal side",
                    (10, h - 10), font, 0.45 * s, (200, 200, 200), 1)

        # Big GOAL / GOAL STOPPED message
        if self.last_result and now < self.banner_until:
            if self.last_result == "GOAL":
                title, sub, color = "GOAL!", "Team +1 goal", (0, 150, 0)
            else:
                title, sub, color = "GOAL STOPPED!", "Saved by the goalkeeper", (200, 100, 0)

            band_top, band_bottom = int(h * 0.36), int(h * 0.64)
            band = frame.copy()
            cv2.rectangle(band, (0, band_top), (w, band_bottom), color, -1)
            cv2.addWeighted(band, 0.75, frame, 0.25, 0, frame)

            # shrink the title if it would not fit the screen width
            font_big = cv2.FONT_HERSHEY_DUPLEX
            base_w = cv2.getTextSize(title, font_big, 1.0, 1)[0][0]
            title_scale = min(2.4 * s, 0.9 * w / base_w)
            (tw, th), _ = cv2.getTextSize(title, font_big, title_scale, 5)
            cv2.putText(frame, title, ((w - tw) // 2, int(h * 0.50) + th // 4),
                        font_big, title_scale, (255, 255, 255), 5)

            (sw, sh), _ = cv2.getTextSize(sub, font, 0.8 * s, 2)
            cv2.putText(frame, sub, ((w - sw) // 2, int(h * 0.50) + th // 4 + int(40 * s)),
                        font, 0.8 * s, (255, 255, 255), 2)
