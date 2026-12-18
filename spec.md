Mobile visual 
measurement 
and evaluation 
20 
1) The application establishes wireless communication with the 
robot and receives charging status and current tilt-angle 
information; these data are displayed live on the interface and 
communication occurs at 1 Hz. 
2) The robot's motion and direction are detected from the camera 
and displayed to the user in real time. 
3) According to the task selected from the interface, whether the 
robot successfully completes the task is evaluated automatically. 
4) Each test automatically produces a results report with video or a 
timestamped record; the result cannot later be manually changed 
to "pass." 
Each satisfied condition = 
5; 
otherwise = 0. 

5.2 Mobile Camera-Based Evaluation Application
The mobile application must monitor the robot's task using the smartphone's own camera and its wireless communication with the
robot, display basic status information to the user, and report the results automatically.
• Before the test, the phone is placed in a fixed position from which the robot's motion area is visible, while the robot is positioned
balanced and stationary.
• The user confirms through the application that a wireless connection with the robot has been established, and the application
begins presenting charging-status and tilt-angle information received from the robot. The application receives this information from
the robot at 1 Hz. The connection must not be interrupted for more than 2 s while the application is running.
• For the start of the test, the user selects the task to be performed from the interface.
Tasks to Be Tested: 
Task Name Task Module Success Metric 
Static Balance Module A Remain balanced for 30 s 
Robot Guidance Module B Correct direction and distance 
traveled (0.8-1.2 m range) 
Charging Module C Detection of charging start 
within 5 s 
Integrated Task Module E Successful transport of the 
medication box 
 
• Charging status is measured using the camera (the robot's position relative to the charging station), the robot's tilt (its docking state 
at the charging station), and battery-level information. 
• When the user presses the "Start Test" button, that moment is accepted as the start timestamp of the test duration and the 
application starts camera recording. 
• During the task, the robot's position and motion are tracked by the camera while charging and tilt information received from the 
robot are displayed live on the interface. The interface also measures elapsed time with a timer. 
• The robot's motion state (moving, turning, static balance, recovery/rebalancing) and direction information (forward, backward, 
right, left) are presented to the user live through the interface. 
• When the task is completed or the time expires, the user presses the "End Test" button, or the application automatically detects 
the predefined completion condition and terminates the test. 
• At this point, the application automatically determines whether the selected task has been completed successfully based on the 
measured duration (±2 s tolerance), distance traveled (0.8-1.2 m range) and motion direction, the robot's final position, and the 
condition of the transported item. 
• The result is stored together with a video or timestamped record, the measured values, and the pass/fail decision in a form that 
cannot later be manually altered.