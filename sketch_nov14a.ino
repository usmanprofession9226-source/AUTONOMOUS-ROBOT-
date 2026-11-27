#include <ESP32Servo.h>

Servo myServo;

char command = 'C';
char lastCommand = ' ';

void setup() {
    Serial.begin(115200);

    myServo.setPeriodHertz(50);
    myServo.attach(18, 500, 2400);

    myServo.write(90);
}

void loop() {

    while (Serial.available() > 0) {
        char received = Serial.read();

        if (received == 'L' ||
            received == 'C' ||
            received == 'R') {
            command = received;
        }
    }

    if (command != lastCommand) {

        if (command == 'L') {
            myServo.write(0);
        }

        else if (command == 'C') {
            myServo.write(90);
        }

        else if (command == 'R') {
            myServo.write(180);
        }

        lastCommand = command;
    }
}