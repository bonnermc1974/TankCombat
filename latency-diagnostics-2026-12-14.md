# Latency diagnostics: Wi-Fi laptop client to desktop host (2026-12-14)

## Summary

The laptop client saw "Input lag" spikes of 100–270 ms and corrections in the hundreds (425 by the end of one match). The host showed 17 ms.

- **Root cause (most of it):** the network path between the router and the host, not the game code. While the laptop pinged the router and the host at the same time, 9% of pings to the host took over 50 ms, against 0.8% to the router.
- **Fixed on the laptop:** Wi-Fi power saving was on, which is the Fedora default. It is now off. That alone did not remove the spikes.
- **Next step:** check the host's network link. If it is on Wi-Fi, turn off adapter power saving or use a cable. Then look at the host's own game logs.
- **Game-side follow-ups:** corrections arrive in bursts after each stall, and the client has an unexplained frame hitch of about 100 ms. Details below.

## Setup

| | Laptop (client, `--join`) | Desktop (host) |
|---|---|---|
| Address | 192.168.0.130 | 192.168.0.232 (game port 41971) |
| Link | Wi-Fi "Bonner 5G": 5 GHz channel 153, 80 MHz, Wi-Fi 6, signal -47 dBm, about 1200 Mbit/s receive | Unknown. **Please check.** |
| OS / runtime | Fedora (Linux 7.0.4-200.fc44), Python 3.14.6, pygame-ce 2.5.8, SDL 2.32.10 | |
| Build | Combat 0.1.0, build step 5 | |

Note: the laptop uses **pygame-ce** rather than pygame, because pygame has no Python 3.14 wheel and its source build fails without the SDL headers. `requirements.txt` was changed to `pygame-ce>=2.5` locally; that change is not committed.

## 1. What the "Input lag" HUD number measures

`Input lag` on the HUD and `ping` in the log both come from `client.rtt` (`game/net/client.py`, `_on_snapshot`). It is the time from sending input seq N until the first snapshot whose `ack >= N` arrives. That includes:

- the network round trip
- the host's adaptive input buffer (`_next_input` in `game/net/host.py`; up to `HOST_INPUT_BUFFER_MAX` = 4 ticks, about 67 ms)
- the wait for the next snapshot (`SNAPSHOT_RATE` = 30 per second, so up to 33 ms)
- tick quantization

So a baseline of **75–100 ms on a LAN is expected by design**. The host reads 17 ms because its local player skips the network. Only the spikes above that baseline point to a network problem.

## 2. Client game logs

Files: `combat-20261214-210750-join.log` and `combat-20261214-211558-join.log`, in this same folder. One stats line is written every 10 s.

- Rendering is healthy: 230–245 fps and a steady 60 ticks/s.
- The baseline ping is 75–100 ms with 5–7 pending inputs.
- **Stalls:** during a stall, ping rises to 226–273 ms, `last snapshot` is 173–272 ms old, and `pending` climbs to 18–24. Nothing arrived from the host for about a quarter of a second.

  ```
  21:17:48 ping 226 ms, corrections 108, pending 22, last snapshot 241 ms ago
  21:19:58 ping 265 ms, corrections 300, pending 24, last snapshot 272 ms ago
  21:09:21 ping 273 ms, corrections  56, pending 22, last snapshot 240 ms ago
  ```

- **Corrections jump in bursts around those stalls:** 46 → 93, 228 → 294, 339 → 402. They stay flat during calm windows. A likely mechanism: during a stall the host runs out of client input and repeats the last one (`starved`). When the backlog arrives, it skips ahead (`skipped`). In both cases the client's prediction no longer matches what the host ran.
- **Unexplained frame hitch:** in about every other 10 s window, `worst frame` is 83–154 ms, against 5–10 ms in the others. It never reaches the 250 ms threshold (`SLOW_FRAME_S`), so no slow-frame line is written. Because the socket is polled once per frame, a 100 ms frame also delays receiving packets.

## 3. Network tests from the laptop

All tests were run from the laptop with `ping`. "60 Hz" means `-i 0.016`, about the game's send rate.

| # | Test | Laptop Wi-Fi power save | Result |
|---|---|---|---|
| 1 | Host, 5 Hz, 30 pings | on | avg 5.0 ms, max 6.0 ms, 0% loss. **Looks fine at a low rate.** |
| 2 | Host, 60 Hz, 1200 pings | on | avg 24.1 ms, **max 301.7 ms**, mdev 56.8 ms, 0% loss |
| 3 | Host, 60 Hz, 1200 pings | off | avg 15.4 ms, max 275.2 ms, mdev 43.7 ms. Run right after reconnecting. |
| 4 | Host, 60 Hz, 1200 pings | off | 0 pings over 50 ms. A clean run. |
| 5 | Router 192.168.0.1, 60 Hz, 600 pings | off | avg 1.4 ms, max 12.0 ms |
| 6 | Host, 60 Hz, 1800 pings | off | median 3.6 ms, p99 237 ms, max 300 ms, **150 pings over 50 ms (8%)** |
| 7a | **Router**, 60 Hz, 1800 pings, run **together with 7b** | off | median 1.1 ms, p99 12.3 ms, max 275 ms, **14 over 50 ms (0.8%)** |
| 7b | **Host**, 60 Hz, 1800 pings, run **together with 7a** | off | median 3.6 ms, p99 242 ms, max 300 ms, **164 over 50 ms (9%)** |

**How to read this:**

- A 5 Hz ping hides the problem; only a steady 60 Hz stream exposes it.
- The spikes come in bursts: one run was completely clean, then the next had 8–9% of pings over 50 ms.
- Test 7 is the key one. Over the same 30 seconds, the laptop's own Wi-Fi link to the router was nearly clean, while the path to the host had more than 10 times as many spikes. The remaining stalls therefore sit on the **router→host leg or on the host itself**.
- Spikes reaching about 300 ms match the roughly 240 ms snapshot gaps in the game logs.

## 4. Change made on the laptop

```bash
nmcli connection modify "Bonner  5G" 802-11-wireless.powersave 2   # 2 = disable
nmcli connection up "Bonner  5G"
iw dev wlp0s20f3 get power_save                                    # -> Power save: off
```

The setting persists across reboots. To undo it, set `powersave 0` instead of 2.

Note: GNOME's "Power Saver" power profile is a separate setting and does not control this. GNOME Settings has no toggle for Wi-Fi power saving.

## 5. Next steps

**On the host (desktop):**

1. Is it on Wi-Fi or Ethernet?
   - Windows on Wi-Fi: in Device Manager → Network adapters → the Wi-Fi adapter, untick "Allow the computer to turn off this device" on the Power Management tab. On the Advanced tab, set any "Power Saving Mode" / "MIMO Power Save" option to off or maximum performance. In the power plan, set "Wireless Adapter Settings" to Maximum Performance.
   - Linux on Wi-Fi: run the same `nmcli` change as above.
   - The quickest test is to plug in a cable and repeat test 7.
2. Review the host-side logs from the same sessions (`%APPDATA%\Combat\logs` on Windows, `~/.local/share/Combat/logs` on Linux). Look for slow frames, `worst frame`, and the peer's starved/skipped counters around 21:09:21, 21:17:48 and 21:19:58.
3. Repeat test 7 from the laptop after the change: `ping -c 1800 -i 0.016 <host>` and `ping -c 1800 -i 0.016 192.168.0.1` at the same time.

**In the game (worth doing either way, since players will often be on Wi-Fi with power saving left on):**

1. Log the host's starved and skipped counts for each peer in the stats line, if they are not logged already, to confirm how stalls turn into corrections.
2. Recover more smoothly after a stall. For example, raise the minimum host input buffer after a stall, or skip ahead through a backlog more gently.
3. Track down the client frame hitch of about 100 ms that appears roughly every 20 s. Possible causes are garbage collection or a periodic task. Logging frames over about 50 ms, or lowering `SLOW_FRAME_S` for a session, would show it.
4. Consider splitting the HUD "Input lag" number into network RTT and buffering delay, so a reading of 80 ms on a LAN is not mistaken for a network fault.
