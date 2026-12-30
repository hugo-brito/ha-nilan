# Connecting the unit

On the Comfort 250 Top, the Modbus connection of the CTS400 is on the outside, so you don't need to open the unit. You connect three wires to a gateway or adapter, and Home Assistant does the rest.

![Wiring between the CTS400 and a gateway](wiring.svg)

This guide follows [Nilan's installation instructions](https://www.en.nilan.dk/Files/Files/Engelsk/Downloads/3.%20Installation%20instructions/M75_Comfort_250_Top_GB.pdf) (pages 14 to 17) for the Comfort 250 Top, and the installation this integration was tested on. Check the instructions of your own unit first. You do this at your own risk.

## What you need

- **An RS485 gateway or adapter.** The tested one is a Waveshare RS485 TO POE ETH (B), which connects over the network. An RS485 adapter on the Home Assistant machine should also work, but that has only been tested with a simulated unit.
- **A LAN cable** that you can cut in two.

## Wire it

1. Switch off the power to the unit and the gateway.
2. Find the RJ45 socket on top of the unit, next to the USB connector.
3. Cut one plug off the LAN cable. Plug the other end into the unit.
4. Connect three wires to the gateway:

   | Pin | Nilan's name | Type A cable | Type B cable | Gateway |
   | --- | --- | --- | --- | --- |
   | 4 | Modbus A1 (+) | blue | blue | 485A |
   | 5 | Modbus B1 (-) | blue/white | blue/white | 485B |
   | 1 | GND | green/white | orange/white | GND |

5. Insulate the other five wires one by one, so that none can touch.

The colors depend on the cable: look through the plug, and if the wire on pin 1 is green/white, it's type A. The names on a gateway can differ. GND is the ground next to 485A and 485B, not the earth symbol.

> [!WARNING]
> The socket looks like a network port, but it isn't one. Never plug it into a router or a switch. The other pins do other jobs, such as the fire thermostat and the user selections, so a loose wire can change what the unit does.

Nilan asks for a twisted pair for A1 and B1, which the blue wires of a LAN cable are. It also asks for a 120 ohm resistor between them at both ends, and at most 200 meters of cable.

Is Nilan's own gateway connected? Remove it first. Only one device can be in charge of a Modbus connection.

## Set up a Waveshare gateway

Open the gateway's web page. Its address is `192.168.1.200` when it's new. If your network uses other addresses, Waveshare's [Vircom tool](https://www.waveshare.com/wiki/RS485_TO_ETH_(B)) can find it.

| Setting | Value |
| --- | --- |
| Protocol | Modbus TCP to RTU |
| Work Mode | TCP Server |
| Device Port | 502 |
| Baud Rate | 19200 |
| Databits | 8 |
| Parity | Even |
| Stopbits | 1 |
| Flow control | None |

Then:

- Give it an address in your network that doesn't change.
- Change its password. Modbus itself has no password, so anyone who can reach the gateway can control the unit. Never make it reachable from the internet.

Now [add the integration](../README.md#setup) with the address of the gateway, port 502 and unit ID 30.

## If it can't connect

Home Assistant says that the controller did not return the expected readings. Check these in order:

1. **Swap the wires on 485A and 485B.** Not everyone means the same with A and B. The tested installation was silent too, until they were swapped. It does no harm.
2. **Compare the gateway's settings** with the table above. *Modbus TCP to RTU* is the one that is easily missed.
3. **Can you open the gateway's web page?** If not, the problem is in your network, not in the wiring.
4. **Is something else using the connection?** For example Nilan's gateway, or a Modbus entry in your configuration.
5. **Has someone changed the unit's Modbus settings?** It normally uses unit ID 30, 19200 baud and even parity.
6. **Is the controller really a CTS400?** Check its label.

Still stuck? [Open an issue](https://github.com/hugo-brito/ha-nilan/issues) with your unit, controller, gateway and what you tried. A photo of the wiring helps.
