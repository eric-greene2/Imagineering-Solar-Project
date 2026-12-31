Log 1: 12/28/26 | 6:00pm
Tonight, I am going to create the wiring diagram for our device on KiCad.
After looking into power requirements, I will be using AA Duracell batteries
connected in series to power the system. Specifically, the Raspberry Pi Pico
2 W will be connected to 2 AA batteries in series (3V) and the servo motors 
will be connected to 4 AA batteries in series (6V). These will all be connected
to a common ground, but the power lines will be separate. The BOM has been updated
to include these battery holders.

A 25W 40ohm resistor will be used to draw power from the solar cell to analyze power
output. This has been added to the BOM.
