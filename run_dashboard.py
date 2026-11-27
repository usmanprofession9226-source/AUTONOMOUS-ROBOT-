"""
run_dashboard.py - runs your project UNCHANGED and streams live results to the dashboard.

Put this file and goal_dashboard.html in the sketch_nov14a folder, then run:
    python run_dashboard.py
and open  http://localhost:8765  in a browser.

It only OBSERVES GoalJudge (wraps its methods, then calls the originals untouched),
so ball_detection.py, goal_judge.py and the .ino keep exactly the same logic.
"""
import json, os, runpy, sys, threading, time, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)
import goal_judge
J = goal_judge.GoalJudge
PORT = 8765

state = {"goals": 0, "saves": 0, "keeper": "C", "ball": None, "inShot": False,
         "goalSide": "bottom", "lineFrac": 0.9, "event": None, "resets": 0}
cond, ver, last = threading.Condition(), [0], [0.0]


def push(force=False):
    t = time.time()
    if force or t - last[0] >= 0.04:          # ~25 updates/sec
        last[0] = t
        with cond:
            ver[0] += 1
            cond.notify_all()


def sync(j):
    state.update(goals=j.goals, saves=j.saves, keeper=j.keeper_zone, inShot=j.in_shot,
                 goalSide=j.goal_side, lineFrac=round(j.line_frac, 3))


o_update, o_finish, o_pos, o_reset = J.update, J._finish, J._finish_by_position, J.reset_score
o_move, o_flip, o_keeper = J.move_line, J.flip_side, J.set_keeper


def update(self, ball, width, height, now):
    o_update(self, ball, width, height, now)
    try:
        sync(self)
        state["ball"] = None if ball is None else {
            "x": round(ball[0] / width, 3), "d": round(self._dist(ball[1], height) / height, 3)}
        push()
    except Exception:
        pass


def by_position(self, zone, now):
    self._dash_pos = True
    try:
        o_pos(self, zone, now)
    finally:
        self._dash_pos = False


def finish(self, saved, now):
    try:
        zone, keeper = self.last_zone, self.keeper_zone
        if saved and getattr(self, "_dash_pos", False):
            why = "covered"                                   # ball reached the line where the keeper was
        elif saved and self.closest is not None and self.last_d is not None \
                and self.last_d - self.closest >= goal_judge.BOUNCE_PX:
            why = "bounce"                                    # deflected back
        elif saved:
            why = "stall"                                     # ball stuck in front of keeper
        else:
            why = "late" if zone == keeper else "open"        # keeper still moving / wrong zone
    except Exception:
        zone = keeper = why = None
    o_finish(self, saved, now)
    try:
        sync(self)
        eid = (state["event"]["id"] + 1) if state["event"] else 1
        state["event"] = {"id": eid, "type": "SAVE" if saved else "GOAL",
                          "zone": zone, "keeper": keeper, "why": why}
        push(True)
    except Exception:
        pass


def reset_score(self):
    o_reset(self)
    state["event"], state["resets"] = None, state["resets"] + 1
    sync(self); push(True)


def keeper_cmd(self, zone, now):
    o_keeper(self, zone, now); sync(self); push(True)


def move_line(self, d):
    o_move(self, d); sync(self); push(True)


def flip_side(self):
    o_flip(self); sync(self); push(True)


J.update, J._finish_by_position, J._finish, J.reset_score = update, by_position, finish, reset_score
J.set_keeper, J.move_line, J.flip_side = keeper_cmd, move_line, flip_side


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/events"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            seen = -1
            try:
                while True:
                    with cond:
                        if ver[0] == seen:
                            cond.wait(1.0)             # also acts as a heartbeat
                        seen = ver[0]
                    self.wfile.write(("data: " + json.dumps(state) + "\n\n").encode())
                    self.wfile.flush()
            except Exception:
                return
        try:
            body = open(os.path.join(HERE, "goal_dashboard.html"), "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
        except OSError:
            body = b"goal_dashboard.html not found next to run_dashboard.py"
            self.send_response(404)
        self.end_headers()
        self.wfile.write(body)


srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
print(f"Dashboard live at http://localhost:{PORT}")
threading.Timer(1.5, lambda: webbrowser.open(f"http://localhost:{PORT}")).start()   # auto-open the browser

runpy.run_path(os.path.join(HERE, "ball_detection.py"), run_name="__main__")
