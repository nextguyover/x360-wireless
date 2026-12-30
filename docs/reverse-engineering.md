# How we reverse engineered the Xbox 360 wireless controller

> [!NOTE]
> This reverse engineering work was largely performed by LLMs. This document was authored by LLMs based on the git history of the development repo, and has been provided for educational purposes. No Microsoft firmware or drivers were disassembled and analysed during this process

Our first sweep of the 2.4 GHz band took 114 seconds. In that time our ESP32 actually listened for **420 milliseconds**. Somewhere in the gaps, a controller could have sent thousands of packets.

Four days later, an unmodified controller connected directly to an ESP32 and we played a game on a PC. We used the same kind of board throughout. What changed was how much we knew about when to listen, where to tune and which samples were worth keeping.

This is the story of how we got there, including the experiments that led us astray. We worked with one Xbox 360 and one controller. The capture modes described here were experimental tools. For the results in a form you can implement, see the [protocol specification](../README.md#protocol-specification) and [Python reference](../reference/x360_protocol.py).

## 1. What we knew going in

Microsoft's [FCC test report for the Wireless Receiver for Windows](https://fccid.io/m/9de6c12399e2c9b5bcf303c0a245ddb623eff27d8032261bcf2cabd78cbeff73.pdf) gave us a place to start.

| Property | Starting assumption |
|---|---|
| Band | 2402–2482 MHz |
| Channels | 41, spaced 2 MHz apart |
| Modulation | Gaussian minimum-shift keying (GMSK) |
| Data rate | About 1.3333 Mbit/s |
| Access to the radio channel | Frequency hopping and time division |

For binary GMSK at that rate, we expected one bit every 0.75 µs and a frequency deviation of about ±333 kHz. We had no example packets, no way to recognise one and no idea how long the radio stayed on any given channel.

Our first goal was to capture one genuine Xbox transmission and turn it into bits.

## 2. An ordinary ESP32 as a software-defined radio

We started with [ESP-SDR](https://github.com/ESPARGOS/esp-sdr) on an original ESP32 DevKit. The working board had an ESP32-D0WD-V3, a 40 MHz crystal and a CH9102 USB-to-serial bridge.

ESP-SDR gave us access to the radio waveform before the Wi-Fi modem tried to interpret it. Each sample was a pair of numbers, I and Q, describing the signal as a point in a plane. The distance from the centre told us its amplitude. How quickly it rotated told us its frequency relative to the receiver's tuning.

We could set the centre frequency, receiver filter and gain, then ask for a block of up to **16,380 complex samples**. We timed the captures on the ESP32 to check what that meant in practice.

| Sample rate | Time in a full buffer | Measured capture time | Samples per expected symbol |
|---:|---:|---:|---:|
| 16 MS/s | 1,023.75 µs | 1,025–1,026 µs | 12 |
| 40 MS/s | 409.50 µs | 411 µs | 30 |
| 80 MS/s | 204.75 µs | 206 µs | 60 |

At 80 million samples a second, tuning to 2442 MHz gave us a view across nearly the whole band. The two ends were ambiguous and sensitivity varied with frequency. At 16 million samples a second we saw a much narrower slice, but we could watch it for five times as long. Both turned out to be useful.

### A millisecond of radio took a quarter of a second to collect

Even with just one byte each for I and Q, a full buffer was 32,760 bytes. Our serial link ran at 2 million baud. With a start and stop bit for every byte, moving the samples alone took at least 164 ms. The original fixed-frequency benchmark measured about 256 ms for the whole transaction.

We tried smaller buffers.

| Samples | Radio time at 16 MS/s | Median cycle on the PC | Time spent sampling |
|---:|---:|---:|---:|
| 16,380 | 1,023.75 µs | 256.05 ms | 0.400% |
| 8,192 | 512 µs | 129.94 ms | 0.394% |
| 4,096 | 256 µs | 66.99 ms | 0.382% |
| 2,048 | 128 µs | 35.82 ms | 0.355% |
| 1,024 | 64 µs | 20.10 ms | 0.319% |

Shorter captures let us revisit a frequency sooner. They also gave us less radio time overall because we paid the overhead of another request each time. Even a perfect serial implementation could only carry 0.625% of the raw samples at 16 MS/s.

We needed the ESP32 to decide what was worth sending.

## 3. The first signals we found belonged to something else

With the Xbox unplugged and the controller off, we swept all 41 channels ten times. We then pressed Guide to make the controller search for a console and repeated the sweep. At 2426 MHz the median power went up by nearly 20 dB.

We stopped sweeping, stayed on 2426 MHz and recorded another 480 snapshots. This time the difference was **0.72 dB**.

Another candidate near 2451.07 MHz had a distinctive waveform. We took 16 µs of it and searched the old recordings. It matched a controller-off capture with a correlation of 0.921. Some other promising signals contained the exact Bluetooth Low Energy advertising preamble and access address.

The off recordings saved us a lot of trouble. Every time we found a promising feature, we could immediately ask whether it was already there before we pressed Guide.

## 4. Teaching the ESP32 what to keep

We built a series of experimental receivers on top of ESP-SDR. Each one did a little more work before handing anything to the PC.

**First we rejected empty captures.** A quick test for power and consistency of phase changes let the ESP32 discard a buffer and immediately take another. With thresholds set high enough to reject everything, it spent 22.29% of its time sampling. At useful thresholds it managed about 1.4–1.6%. Plenty of unrelated signals still passed.

**Then we widened the search.** We alternated between 2422 and 2462 MHz at 40 MS/s with a 38 MHz filter, or stayed at 2442 MHz at 80 MS/s with the filter open. We used the familiar background signal near 2451 MHz to check whether we could still see it at different offsets from the receiver centre.

**Finally we looked for the modulation.** Squaring a complex MSK-like signal brings out a pair of spectral peaks. For the expected Xbox rate, we looked for peaks about 667 kHz either side of the carrier. Requiring both peaks helped reject steady tones, which had fooled our first detector.

We mixed simulated transmissions into copies of real background recordings to test the detector. We varied the frequency, start time, signal level and Gaussian pulse shape.

| Test | Earlier detector | Paired-peak detector |
|---|---:|---:|
| Target rate, 5 dB | 54/240 | 170/240 |
| Target rate, 10 dB | 162/240 | 232/240 |
| Target rate, 15 dB | 230/240 | 240/240 |
| Other rate, 1 Msymbol/s at 10 dB | 174/240 | 30/240 |
| Steady tones | 120/120 | 0/120 |

On the PC we could afford a more expensive check. We fitted short stretches of the waveform to several possible symbol rates and pulse shapes, adjusting the symbol timing and carrier offset. The detector could find our simulated signal, yet the first 819 recordings from controller-off and search trials produced no confirmed Xbox match.

We changed what we were listening to.

## 5. The Xbox was transmitting in standby

We left the controller off and put the ESP32 about 25 cm in front of the console. We recorded the Xbox unplugged, plugged in but in standby, powered on, then unplugged again.

For this experiment we mostly threw the waveform away. The ESP32 split each 80 MS/s snapshot into 16 µs windows and returned timestamps, activity and frequency estimates in batches. That gave us thousands of observations at about 6–7% coverage.

We also added a random delay of up to 500 µs between snapshots. An early hint of an 8 ms rhythm in background traffic had disappeared when we varied the sampling interval. A receiver running on a regular schedule can produce patterns of its own.

### Stacking the observations

Imagine cutting a long recording into strips 8 ms wide and laying them on top of one another. Even if most of each strip is blank, a transmission that keeps happening at the same point will build up into a visible band.

We did this with the timestamps, measuring how often each 250 µs slice of the cycle was active.

| Console state | Activity in the busiest slice |
|---|---:|
| Unplugged | 20.7% |
| Standby | 74.3% |
| On | 84.7% |
| On, repeated | 78.2% |
| Unplugged again | 21.1% |

Two strong bands appeared whenever the console was plugged in. Adjusting the period until the bands lined up most sharply gave about **8,000.16 µs** on the ESP32's clock. We called the first transmission **A** and the second **B**. B began 2,736 µs after A.

The radio was on for roughly 408–416 µs for A and 384–392 µs for B.

In a separate experiment we kept the IQ. With the Xbox on, 63 of 98 selected recordings matched our expected modulation. Unplugged, zero of 35 did. The matches spanned 22 carrier frequencies. The median waveform fit was 0.9966, and all preferred a Gaussian bandwidth–time product of 0.5 among the shapes we tried.

We finally had a repeatable source of Xbox packets. We could even leave the console in standby while we studied them.

## 6. Capturing one whole packet

At 80 MS/s we had 204.75 µs of radio in each buffer. We could see a packet start or finish, but a 400 µs burst could never fit.

We went back to 16 MS/s and tried fixed tunings of 2416, 2449 and 2419 MHz. At 2419 MHz four recordings passed our waveform test all the way across the burst, with quiet samples on both sides.

| Capture | Start within buffer | End within buffer |
|---|---:|---:|
| 062 | 173 µs | 561 µs |
| 068 | 178 µs | 563 µs |
| 070 | 206 µs | 591 µs |
| 112 | 358 µs | 753 µs |

The receiver had been running for only a millisecond each time. That was enough.

## 7. Turning the waveform into bits

We estimated the carrier of each burst, digitally shifted it to the centre and filtered out neighbouring channels. Then we measured how far the IQ point rotated between successive samples.

```python
phase_change = angle(iq[1:] * conjugate(iq[:-1]))
```

At 16 MS/s we had exactly 12 samples per expected symbol. We summed the phase changes over each group of 12, trying different starting positions to find the clearest separation between positive and negative sums. We wrote a positive deviation as `1` and a negative one as `0`.

All four clean bursts shared this opening, earliest symbol on the left.

```text
01010101010101010101010101010101
1101001100010100110110111110001100111000011
```

The first 32 symbols looked like a preamble. The next 43 were identical too. We didn't yet know where synchronisation ended and the header began, but together those 75 symbols gave us a way to find the same packet in other recordings.

We searched the old IQ again, including files that had failed the original modulation screen.

| Recording | Exact matches |
|---|---:|
| Standby at 2419 MHz | 20 |
| Standby at 2416 MHz | 12 |
| Standby at 2449 MHz | 15 |
| Powered on, wideband | 22 |
| Both unplugged controls | 0 |

That made 69 exact matches across 21 carrier frequencies. From here on we could line packets up at the first alternating symbol and call it symbol zero.

## 8. Finding structure before we knew what anything meant

We put the aligned packets in rows and counted how often each column changed. A few boundaries stood out immediately.

| Symbols | What we saw with the controller off |
|---|---|
| 0–74 | Common opening |
| 75–77 | Three bits that varied |
| 78–91 | Nearly constant |
| 92–110 | Changed frequently |
| 111–430 | A recurring block of 320 bits |
| 431–478 | A different 48-bit ending on almost every packet |
| 479–510 | An extra pattern on the longer packets |

To find the end independently, we looked for a sustained fall in power. A brief dip could be fading, so we required the level to stay low after the crossing. The endings clustered around symbols 488 and 520. The difference was 32 symbols, exactly 24 µs.

Only then did we compare the two groups with the header. When symbol 77 was high, the burst was usually short. When it was low, the burst was usually long. We kept the same detection rules and checked fresh recordings in standby and with the console on.

Later, when we could identify A and B separately, we found that symbol 77 was 0 in A and 1 in B. A carried 511 modulated symbols and B carried 479. A ended with four copies of `11000011`.

Why had our first measurements been longer? The console put out plain carrier for about 23 symbol periods before the first bit and another seven after the last. The power meter saw all of it.

## 9. Finding the controller

We booted the Xbox with a display connected, checked that the user picker was visible and switched on the controller. Once the controller connected, a third band appeared in our timing plot. Activity in that part of the cycle rose from 4.1% to 80.6%, even though average activity across the whole cycle barely changed.

We called the new transmission **C**. Its opening was about 3,561 µs after A.

![One 8 ms slot, with A at 0, B at 2736 µs and C at 3561 µs](images/slot.svg)

We left the console running and repeated the test.

| Controller state | Activity in the C window |
|---|---:|
| Idle | 86.7% |
| Left bumper held | 86.1% |
| Idle again | 83.1% |
| Right bumper held | 88.4% |
| Controller off | 3.2% |

A small imperfection in the radios helped us separate the transmitters. Relative to our ESP32, one group of signals was about 20–23 kHz above the nominal channel centre. Another was only 10–12 kHz above it. We aligned the lower-offset group and found a different opening.

```text
01010101010101010101010101010101
0001011001110101100111000011
```

We then searched for those 60 symbols without using frequency error as a condition. Allowing up to three wrong bits, we found the opening in 64 of 337 connected recordings and none of 83 controller-off recordings. The power often fell near symbol 340 or 341, about 255 µs after the opening.

We could finally pick out a controller packet. Now we just had to find the buttons.

## 10. Holding a button appeared to do nothing

We recorded the controller at rest, held LB, released it, then held RB. The same 270-symbol string turned up in all four conditions. No single bit reliably distinguished either bumper from idle.

We tried tapping instead of holding. We reversed the order of the bumpers, compared taps with the idle intervals immediately before and after them, and repeated the experiment on the same radio channels. We still couldn't map a button.

We had two problems. We were catching very few packets, and we had made a bad assumption about what a controller sends while a button is down. We tackled the first problem first.

## 11. Keeping only the useful 288 microseconds

With a known controller opening, we could move packet detection onto the ESP32. We called this capture mode FAST.

1. Take a full 16,380-sample snapshot at 16 MS/s.
2. Estimate where a candidate signal sits in the sampled band.
3. Shift it to baseband digitally and apply a 15-tap filter.
4. Keep every fourth sample. At 4 MS/s that leaves three samples per symbol.
5. Try all three timing positions against the 60-symbol opening. Allow up to three mismatches.
6. On a match, send 1,152 complex samples around the opening, normally including 16 µs before it.

That last window was 288 µs long, just enough for a roughly 255 µs controller burst and some margin. A packet near the end of the original buffer could still be cut short.

| Measurement | Earlier trigger | FAST |
|---|---:|---:|
| Bytes of IQ per hit | 32,760 | 2,304 |
| Time spent sampling | 1.16% | 14.90% |
| Matching windows per second | 0.87 | 4.92 |

We checked the result by running FAST, the old trigger, then FAST again without moving anything. All 173 saved FAST windows still matched the opening when decoded on the PC. Only 122 had enough samples for the first 330 symbols. We kept track of which parts of each packet we had actually seen.

### Why tune to 2419 MHz when every Xbox channel is even?

Tuning to an odd frequency put the Xbox carriers at convenient offsets on either side of the receiver centre. It also kept them away from the DC offset at the centre itself.

```text
Xbox channel (MHz)   2412  2414  2416  2418       2420  2422  2424  2426
Offset (MHz)           -7    -5    -3    -1    0    +1    +3    +5    +7
                                              ↑
                                         LO at 2419 MHz
```

We noticed more errors near the edges. To find out whether a particular Xbox channel was poor or our receiver was distorting it, we alternated the local oscillator (LO) between 2419 and 2423 MHz in an A-B-B-A order.

The carrier at 2426 MHz moved from +7 to +3 MHz. At the same time, 2416 MHz moved from −3 to −7 MHz. The worse results followed the edge of the receiver band in both directions. In the repeated comparison the median error counts at the edges were 6.5 and 7.5, against zero at the inner positions.

We restricted the search to **−3, −1, +1 and +3 MHz** and cycled through eleven centre frequencies.

```text
2405, 2443, 2479, 2435, 2471, 2427, 2465, 2421, 2457, 2413, 2449 MHz
```

Together they covered all 41 channels. Each snapshot still covered only four of them, and three channels came up twice per sweep. We accounted for that when comparing packet counts.

The recordings were much cleaner. Holding a bumper still didn't give us a reliable bit.

## 12. The difference between moving a stick and holding it still

We switched to analogue controls. The PC read out instructions and logged the time of each prompt. We moved one stick, held it at a fixed position, moved it back, then repeated the movement at different speeds. We tried the triggers separately.

The revealing comparison was between **moving a stick and keeping it off-centre**. Movement produced lots of packets with large changes. Once the stick stopped, the familiar repeating packets came back.

We split the packets into two groups according to how much they differed from the most common one. Then we looked for a way to tell the groups apart using just the beginning of each packet. Four symbols stood out.

| Symbols 63, 91, 94 and 95 in time order | What we eventually called it |
|---|---|
| `0111` | Idle packet, or filler |
| `1000` | Input report |

To check that we hadn't simply rediscovered the rule we'd used to select the examples, we took four other recordings. We used those four early bits to predict the group, then checked only symbols 100–329. Of 2,493 packets, 2,484 had one of the two patterns. Every classified packet agreed with the independent check. We left the other nine unclassified.

Those four bits were a convenient test for the two common packet types. Pairing and connecting would later introduce others.

### Where the button presses went

With the sticks and triggers still, a press usually produces one report. A release produces another. In between, the controller keeps transmitting every 8 ms.

```text
                press A                  release A
                   ↓                         ↓
Packets      F  F  R  F  F  F  F  F  F  F  F  R  F  F
A held       ──────└─────────────────────────┘

F = idle packet    R = input report
```

The idle packets are identical whether A is down or up. In one later recording an untouched controller sent just **one input report in 168,463 packets**, about 22 minutes. A listener that missed the press could spend the next minute looking at perfect packets and still have no idea the button was down.

While a stick or trigger moves, the controller sends reports in most slots. Each report includes all the buttons. That gave us a way to make a held button visible over and over again.

## 13. Finding the bytes and mapping the controls

We separated out the reports and counted changes at each symbol while moving individual controls. The boundaries started falling on multiples of eight.

| Movement | Symbols that varied |
|---|---|
| Left trigger | 112–119 |
| Right trigger | 120–127 |
| Left stick | 128–159 |
| Right stick | 160–191 |

We tested all eight possible ways of grouping the bits into bytes. Starting at symbol zero usually gave the clearest boundaries, though the score alone was close. The fact that independent movements lined up with the same byte boundaries was more convincing.

### The trick was to keep pumping the right trigger

The PC asked us to move RT continuously, hold one button for 13 seconds, release it for seven seconds, then move on to the next button. We ignored three seconds on either side of the prompts. A recorded prompt time only told us when the computer spoke.

We compared each hold with the intervals where only RT was moving. A bit that followed LB through the hold and returned to its old value on release was a candidate for LB. We then checked combinations using the mapping we'd already made.

| Symbol | Control | Symbol | Control |
|---:|---|---:|---|
| 96 | Right stick click | 104 | Y |
| 97 | Left stick click | 105 | X |
| 98 | Back | 106 | B |
| 99 | Start | 107 | A |
| 100 | D-pad right | 108 | Unused in our reports |
| 101 | D-pad left | 109 | Guide |
| 102 | D-pad down | 110 | RB |
| 103 | D-pad up | 111 | LB |

LB+RB, both stick clicks and combinations of D-pad directions and face buttons gave the expected combinations of bits. We confirmed Guide separately. Sync turned out to start a separate exchange.

## 14. Why a released trigger read 0x88

The 20 bytes beginning at symbol 96 in an idle packet looked like this.

```text
CD 21 5D 88 65 BD 44 EF 34 85 76 21 96 F5 13 BC D2 15 D8 86
```

The right trigger read `88` in hex when released and `77` at full travel. Those are exact complements. The left trigger did the same thing with `5D` and `A2`. We tried XORing the reports with the idle bytes.

```text
RT released      0x88 XOR 0x88 = 0x00
RT fully down    0x77 XOR 0x88 = 0xFF
```

Intermediate values followed the trigger movement. The same operation made the button bits read 1 when pressed and 0 when released. Grouping the stick bytes into little-endian signed pairs gave four axes centred around zero, with positive values for right and up.

| Decoded body bytes | Contents |
|---|---|
| 0–1 | Buttons |
| 2, 3 | Left and right triggers, 0–255 |
| 4–5, 6–7 | Left stick X and Y |
| 8–9, 10–11 | Right stick X and Y |
| 12–19 | Zeros in the input reports we saw |

The apparent 20-byte mask was part of a repeating [62-symbol whitening sequence](../README.md#whitening-sequence). We later recognised the same pattern in the console packets, starting at a different point in the sequence. It stayed the same across every recording of our pair of devices.

## 15. Predicting the next frequency

We could read an input report when we caught one. To play a game we had to be on the right channel before the report arrived.

We numbered the carriers 0 to 40, with channel `n` at `2402 + 2n` MHz. In the early wideband timing data, **B was 20 channels ahead of A**, wrapping around at 41, in 442 of 446 observed pairs. All four exceptions involved the two band edges that our 80 MS/s tuning couldn't distinguish.

Then we scheduled pairs of snapshots around C and the following A. They used the same channel in 1,902 of 1,923 early pairs and 5,669 of 5,691 later ones.

```text
              A        B        C
Slot 1       10       30       25 ──┐
Slot 2       25       04       ..   │
              ↑                     │
              └─────────────────────┘
```

Hearing C told us where A would be about 4.4 ms later. We needed to work in the other direction. Could we look at A and tell where C was going to be?

### A header and an independent frequency measurement

We built a capture mode called LINK. At 2442 MHz it sampled the start of A at 40 MS/s, kept every fifth IQ sample for offline decoding, then switched to 80 MS/s to measure the carrier of C. The two observations came from the same slot. We could compare each header with an answer measured independently of the bits we were trying to interpret.

Earlier carrier measurements had given us a clue. Almost every ordinary pair gave one of just four values for `(2*C - A) % 41`. They were 40, 0, 4 and 5.

Suppose the channel came from a seven-bit number reduced modulo 41. Shifting that number right by one drops either a 0 or a 1. A new high bit adds either 0 or 64. Double the result and subtract the old number and the possibilities are 0, −1, 128 and 127. Modulo 41, those are exactly the four values we'd seen.

We looked for overlapping seven-bit windows in the console header. Symbol 103 tracked the incoming bit, and symbol 110 tracked the bit about to drop out.

```python
# bits is a string in transmission order, with the preamble starting at 0.
v = int(bits[103:111], 2)
current_a = (v & 127) % 41
predicted_c = (v >> 1) % 41
```

Take `00110011`. The last seven bits give 51, or channel 10 after wrapping. The first seven give 25. A at 2422 MHz told us to expect C at 2452 MHz.

On three recordings, after checks for timing, signal quality and consistency with the observed A carrier, this predicted C correctly in 539/573, 256/280 and 254/275 pairs. That was good enough to try live. The remaining errors would reveal another part of the protocol.

## 16. Retuning in less than 3.56 ms

We had about 3.56 ms between the two openings. Sending one full buffer to the PC took at least 164 ms. The PC could estimate the slot period and phase beforehand, but the ESP32 had to make every decision between A and C itself.

The first working follower did the following.

1. Wait for the expected A window at 2442 MHz with a 38 MHz filter.
2. Take 200 µs of IQ at 40 MS/s. Find the opening and read symbols 103–110.
3. Check the current-channel bits against the observed carrier, allowing for the frequency ambiguity in the reduced samples.
4. Calculate C and temporarily retune the receiver's phase-locked loop (PLL) through the ESP32 ROM routine `rom_set_rf_freq_offset()`, keeping the existing calibration.
5. Set the local oscillator 1 MHz above C, or 1 MHz below at 2482 MHz. Capture at 16 MS/s, then return to 2442 MHz.

The first version sometimes started the second capture after the packet had begun. We cut the A capture from 240 to 200 µs and tried three symbol timing positions instead of six. Replaying saved IQ let us measure how many successful decodes that shortcut cost before testing on the board.

| Milestone | Median time from the start of the A capture |
|---|---:|
| A samples collected | About 200 µs |
| Header decoded | 2,353 µs |
| PLL call returned | 2,677 µs |
| C acquisition started | 3,314 µs |

The C opening arrived about 3,561 µs after the **A opening**. We started sampling A a little early, so the two timing origins differ. The margin was only a few hundred microseconds.

### Deliberately tuning to the wrong channel

Every fourth test batch we added ten channels to the prediction. We required both the controller opening and the expected end of the burst.

| Tuning | Complete matches / retunes |
|---|---:|
| Predicted | 654/752 |
| Ten channels away | 3/254 |

The successful packets covered all 41 channels. In a second mode we sent 344 demodulated bits per hit instead of IQ. We found 1,019 controller openings in 1,129 retunes, out of 1,440 attempted slots. A missed A header could still prevent any retune at all.

## 17. When the console broke the rule

We suspected the radio sometimes failed to settle after a frequency change. We repeated the measurements with the receiver fixed at 2442 MHz, tuned 1 MHz above and below the prediction, and sweeping independently. We used the following A as a check on the actual C carrier.

All 1,243 measurable offsets in the selected interior-channel tests were within 250 kHz of the expected position. More importantly, we could see some of the same unexpected hops with the receiver sitting still.

We built a mode that stayed at 2442 MHz and took three 200 µs snapshots at 80 MS/s in each slot, one each for A, B and C. Now we could look back through the actual carriers when a prediction failed.

### Three slots back, up to eight slots ahead

Surprisingly often, the unexpected channel was the one used **three slots earlier**. Both console transmissions followed the change. Repeated battery removals gave us stretches of missed replies where we could watch the behaviour develop.

We spent some time looking for an explanation in the packet immediately before the change. We found it by going further back. Symbols 85–91 in both console headers described the slots **two to eight ahead**. A 1 meant ordinary hopping. A 0 told us to reuse the actual A channel from three slots before the target. B reused its own earlier channel.

Several earlier headers described the same future slot. We could take a majority vote and keep a short history of the carriers we had actually heard. In a fresh test with the Xbox on and controller off, all 1,306 substitutions with distinguishable source channels matched the three-slot rule.

In one recording almost every visit to channels 0–12 was replaced. The console appeared to be avoiding a whole block from 2402 to 2426 MHz. Wi-Fi was a plausible cause. We never established exactly what made the console exclude a channel.

### What the rest of the changing header did

The overlapping seven-bit windows were part of a 19-bit shift register at symbols 92–110. We followed the bit that entered at symbol 92 across recordings and found a feedback rule that predicted 8,008 of 8,156 incoming bits in three other recordings.

The register sometimes took extra steps. It skipped low seven-bit values of 123 or more and choices that would immediately repeat a channel. That explained why the original one-step prediction sometimes failed even on a clean header.

The [full hopping rule](../README.md#channel-hopping) let a passive receiver carry on through missing console packets. The released ESP32 host has an easier job. It chooses its own schedule and always announces ordinary hopping. It doesn't implement the Xbox's channel avoidance.

## 18. Why a good opening could still give us phantom buttons

In one comparison, remembering the schedule through gaps raised the share of slots where we caught C from 85.3% to 96.7%. Then we checked what was inside those packets.

Idle packets gave us a convenient test signal. We knew the expected value at every button position. In some recordings we were finding nearly every opening but reading buttons that nobody had pressed.

On automatic gain the amplitude in the raw IQ sometimes swung by a factor of six **within one packet**. With fixed gain it changed by a factor of about 1.0–1.1. We tried several fixed gain settings, then ran 16 randomised pairs of automatic gain and fixed gain index 50.

| Measurement | Automatic | Fixed at 50 |
|---|---:|---:|
| Controller openings caught per elapsed slot | 98.1% | 99.5% |
| Idle packets with a wrong button bit | 2,574/9,139 | 0/10,958 |
| Idle packets with intact button bits per elapsed slot | 59.6% | 99.5% |

We later used 34 when we needed to hear the console reliably with the controller off. These are hardware gain indices for our particular setup. Distance, placement and which radios were active all mattered.

## 19. What the console was telling the controller

The big 320-bit block we'd seen in the first standby packets finally started to make sense. The 62-symbol whitening pattern from the controller lined up with the console at symbol 119. Once we accounted for it, the block split into four 80-bit sections. Each idle section had a ten-bit opening followed by 70 zeros.

When the controller connected, only section one changed. Four sections for four players looked likely, but we only had one controller to test.

We recorded gameplay with vibration and compared it with the controller at rest. Two bytes at symbols 135–142 and 143–150 jumped up and ramped down in small steps. In 1,633 corresponding messages at rest both were zero. Later we drove each motor separately and confirmed the first value controlled the left motor and the second controlled the right.

Repeated power cycles, battery pulls, Sync presses and shutdowns from the console menu let us assign other fields. Symbol 78 rose while pairing was open. Symbol 84 followed the connection. The first section carried distinct messages for pairing, accepting a connection and switching off.

We also suspected symbol 111 told the controller whether its last packet had arrived. Listening could show us when that bit changed. To find out what it made the controller do, we'd eventually need to control it ourselves.

## 20. The last six bytes

Almost every console packet had a different 48-bit ending. Once we could reliably capture whole packets, we collected 3,233 examples across three recordings, including pairing and connected operation. Every ending was distinct.

We compared differences between packets. Combining those differences let us isolate the effect of changing individual message bits, even when several fields had moved together. Within groups of eight symbols, moving a change one position along had the same effect on each of the six output bytes. Where that pattern broke told us something unexpected about the byte boundaries.

For the console's error-correction calculation, the first byte began at **symbol 7**, and the first symbol of each byte was its **lowest** bit. That gave 53 message bytes followed by six bytes of parity.

The byte-to-byte relationship identified a Reed–Solomon code over GF(256), using polynomial `0x171` and six consecutive roots. Accounting for a fixed offset reproduced **all 3,233 endings exactly**. The same code also worked for the controller, this time over symbols 32–327 including the parity, with a different fixed offset.

We could now check a whole packet and repair some reception errors. The [error-correction section](../README.md#error-correction) gives the constants for both directions.

## 21. Taking the Xbox out of the loop

Until the transmission trials, the ESP32 had only listened. Now we needed it to take the console's place, send A and B, then switch back to receive C. We used a second ESP32 as an independent listener so we could compare what actually went over the air with our intended packets.

> [!WARNING]
> The experimental transmitter uses the ESP32 radio outside its normal operating modes. Read [Before you transmit](../firmware/README.md#before-you-transmit) before trying the firmware.

The transmit method came from [ESPIQ](https://github.com/Andste82/espiq). The processor feeds IQ samples directly to the transmitter's digital-to-analogue converter. At 8 MS/s each symbol takes six samples. A 240 MHz processor has just 30 clock cycles between writes. The [receiver firmware](../firmware/README.md) dedicates one core to the radio.

Our first offers, with zeros in place of the unknown parity, got no useful response. After we added the six parity bytes, a previously paired controller started sending recognisable reconnect requests. We compared 45 of them with first-contact packets recorded from the same controller talking to the Xbox. The most common forms agreed in every symbol from 56 through 327, parity included.

We still had to answer at the right moment. The Xbox recordings showed an acceptance message carrying the last four bytes of the controller's own identifier. When our host returned that welcome, the controller sent the expected second packet in the next slot.

![A controller asks to connect and receives the welcome in the next slot](images/connect.svg)

### The first direct connection

| Observation | Result |
|---|---:|
| Time connected before the test ended | 17.0 seconds |
| Connected slots | 2,126 |
| Intact controller packets | 2,096 (98.6%) |
| Longest gap | Two slots |
| Five taps of A | Five presses and five releases |

Both boards saw the taps. The controller was talking directly to an original ESP32 with no Xbox or Microsoft receiver in the loop.

## 22. From a 17-second test to a game

### Fine frequency adjustment

Hopping selected the channel in 2 MHz steps. We also needed a much finer adjustment for the difference between the crystals in the two radios. The host measured the remaining frequency offset in the replies and adjusted its tuning in units of 1/1024 MHz, just under 1 kHz.

In one run the trim went from 0 to −10, −20 and finally −24. The measured offset settled near −5 kHz. The host could save a learned trim and paired controller information to flash while the radio was running.

### Recovering a lost button press

We could finally test our theory about symbol 111. After receiving an input report correctly, we sometimes deliberately cleared the acknowledgement bit. We chose the trials at random and watched what the controller sent next.

| Acknowledgement after a report | Observed repetitions |
|---|---:|
| Normal acknowledgement | 0/71 |
| Cleared for one slot | 52/52 |
| Cleared for three slots | 69/70 |

After an idle packet, doing the same thing produced another idle packet in all 45 trials. The controller repeated a pending report until it saw an acknowledgement.

That answered the question behind our first failed bumper experiments. A passive listener could miss the only copy of a press while the real Xbox acknowledged it. As the receiver, we could ask for it again.

### Playing on a PC

The original ESP32 board used a USB-to-serial bridge. [Gamepad Bridge](../pc/README.md) read the decoded reports and used ViGEmBus to present a wired Xbox 360 controller to Windows games. Vibration commands went back the other way.

The first sweep had spent almost all its time moving samples to the PC. By the time we were playing on a PC, the ESP32 knew when each reply would arrive, which channel to tune to, how to read it and when to ask for another copy. The PC only needed the controller state.
