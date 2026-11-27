import cv2
import numpy as np
import serial
import time

from goal_judge import GoalJudge, LINE_THICKNESS

# Connect ESP32
esp32 = serial.Serial("COM7", 115200, timeout=1)
time.sleep(2)

# Connect external camera
camera = cv2.VideoCapture(1, cv2.CAP_MSMF)

if not camera.isOpened():
    print("External camera open nahi hua!")
    esp32.close()
    exit()

print("Camera connected!")
print("ESP32 connected!")

last_command = None
judge = GoalJudge()

while True:

    success, frame = camera.read()

    if not success:
        print("Video nahi mil rahi!")
        break

    height, width, _ = frame.shape

    now = time.time()
    ball_position = None

    # Screen divisions - 45% LEFT, 10% CENTER, 45% RIGHT
    left_line = int(width * 0.45)
    right_line = int(width * 0.55)

    cv2.line(
        frame, (left_line, 0), (left_line, height),
        (255, 0, 0), LINE_THICKNESS
    )

    cv2.line(
        frame, (right_line, 0), (right_line, height),
        (255, 0, 0), LINE_THICKNESS
    )

    # Convert image into HSV
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)

    # Orange ball range
    lower_orange = np.array([5, 100, 100])
    upper_orange = np.array([25, 255, 255])

    mask = cv2.inRange(
        hsv, lower_orange, upper_orange
    )

    # Remove noise
    mask = cv2.erode(mask, None, iterations=2)
    mask = cv2.dilate(mask, None, iterations=2)

    contours, _ = cv2.findContours(
        mask,
        cv2.RETR_EXTERNAL,
        cv2.CHAIN_APPROX_SIMPLE
    )

    # Select largest orange object
    valid_contours = [
        c for c in contours if cv2.contourArea(c) > 500
    ]

    if valid_contours:

        contour = max(valid_contours, key=cv2.contourArea)

        (x, y), radius = cv2.minEnclosingCircle(contour)

        if radius > 10:

            x = int(x)
            y = int(y)
            radius = int(radius)

            ball_position = (x, y)

            cv2.circle(
                frame, (x, y), radius,
                (0, 255, 0), 3
            )

            # Detect ball position
            if x < left_line:
                position = "LEFT"
                command = 'L'

            elif x > right_line:
                position = "RIGHT"
                command = 'R'

            else:
                position = "CENTER"
                command = 'C'

            # Send only changed commands
            if command != last_command:
                esp32.write(command.encode())
                last_command = command

                judge.set_keeper(command, now)

                print(
                    "Ball:", position,
                    "| ESP32 command:", command
                )

            cv2.putText(
                frame,
                "BALL DETECTED: " + position,
                (20, 40),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.8,
                (0, 255, 0), 2
            )

            cv2.putText(
                frame,
                f"X: {x} Y: {y}",
                (20, 80),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (0, 255, 0), 2
            )

    else:
        cv2.putText(
            frame,
            "BALL NOT DETECTED",
            (20, 40),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (0, 0, 255), 2
        )

    # Decide GOAL / GOAL STOPPED and update scoreboard
    judge.update(ball_position, width, height, now)
    judge.draw(frame, now)

    cv2.imshow("RoboStrike Automatic Goalkeeper", frame)

    key = cv2.waitKey(1) & 0xFF

    if key == ord('q'):
        break

    elif key == ord('r'):
        judge.reset_score()

    elif key == ord('w'):
        judge.move_line(-0.01)

    elif key == ord('s'):
        judge.move_line(0.01)

    elif key == ord('t'):
        judge.flip_side()

camera.release()
esp32.close()
cv2.destroyAllWindows()
