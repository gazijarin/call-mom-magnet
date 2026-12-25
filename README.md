# call mom magnet

a fridge magnet that misses you when you don't call your mom.

<table>
<tr>
<td><img src="docs/magnet.png" width="383" alt="the magnet: a small screen in a yellow case, showing a happy creature with hearts"></td>
<td><img src="docs/story.gif" width="383" alt="she starts happy and close, then drifts away down an empty hallway until she's gone"></td>
</tr>
<tr>
<td align="center">you just called</td>
<td align="center">you don't call for 10 days</td>
</tr>
</table>

every day you don't call, she walks further away. after 10 days, she's gone.

tap your phone on the magnet. it calls your mom, and she comes right back.

## how it works

phone taps the sticker → a shortcut logs the call and calls mom → the magnet sees it over wi-fi

<table>
<tr>
<td><img src="docs/happy.png" width="246" alt="day 0: happy, up close"></td>
<td><img src="docs/tear.png" width="246" alt="day 5: far away and crying"></td>
<td><img src="docs/gone.png" width="246" alt="day 10: an empty hallway"></td>
</tr>
<tr>
<td align="center">day 0</td>
<td align="center">day 5</td>
<td align="center">day 10</td>
</tr>
</table>

## what you need

- [crowpanel esp32-s3 4.2" e-paper](https://elecrow.com/wiki/CrowPanel_ESP32_E-paper_4.2-inch_HMI_Display.html) (board v1.2)
- a 2000 mah lipo battery, 65 × 40 × 6.5 mm
- a jst sh1.0 2-pin lead, to connect the battery
- six 10 × 3 mm magnets
- an ntag215 anti-metal nfc sticker, 25 mm
- a 3d printer, a soldering iron, heat-shrink, super glue
- a mac and an iphone

## build it

### 1. put the code on the board

plug the board into your mac with the cable from its box.

1. download this repo
2. download [circuitpython for this board](https://circuitpython.org/board/elecrow_crowpanel_4_2_epaper/) (the `.bin` file). this was made with 11.0.0.
3. rename it to `crowpanel-cp11.bin` and put it in the `setup` folder
4. open terminal in the repo folder and run these, one at a time:

```
python3 -m venv .venv
.venv/bin/pip install esptool pyserial
.venv/bin/python -m esptool --chip esp32s3 write_flash 0x0 setup/crowpanel-cp11.bin
.venv/bin/python setup/setup.py --new
```

the last one asks for your wi-fi. skip the adafruit part for now. your details stay in your mac's keychain and on the board.

### 2. set up the call

1. make a free account at [io.adafruit.com](https://io.adafruit.com)
2. make a new feed called `mom-calls`
3. click the yellow key and copy your username and key
4. run this and paste them in:

```
.venv/bin/python setup/setup.py --aio
```

### 3. set up your iphone

1. open **shortcuts > automation > + > nfc** and scan the sticker
2. choose **run immediately**, then make a new blank automation
3. add **get contents of url**:
   - url: `https://io.adafruit.com/api/v2/YOUR-USERNAME/feeds/mom-calls/data`
   - method: `POST`
   - header: `X-AIO-Key` = your key
   - json body: `value` = `called`
4. add **call** and pick your mom
5. tap the sticker to test it, then press **menu** on the board. she should show up with hearts.

### 4. connect the battery

⚠️ plus goes to plus. a lipo plugged in backwards can wreck the board, and a shorted one gets dangerously hot.

1. unplug usb. find the **− bat +** marks on the back of the board.
2. plug the lead in and see which of its wires sits at **+**. mark that wire, then unplug it. don't trust the lead's colors.
3. cut the battery's plug off **one wire at a time**. never cut both at once.
4. slide heat-shrink on. solder the battery's red wire to the one you marked, and black to the other. keep the bare ends apart.
5. cover both joints so no metal shows
6. plug it in. she should wake up.

stay nearby the first time you charge it. if anything gets hot, swells or smells, unplug it.

### 5. print the case

print `case/frame.stl` and `case/back.stl` as they are. 0.2 mm layers, no supports.

<table>
<tr>
<td><img src="docs/inside.png" width="383" alt="the layers: frame, board, battery, back, magnets"></td>
<td><img src="docs/back.png" width="383" alt="the back of the case with six magnets"></td>
</tr>
<tr>
<td align="center">what goes where</td>
<td align="center">the back</td>
</tr>
</table>

1. glue the six magnets into the back, one at a time. they snap together hard.
2. put the sticker inside the frame, behind the heart
3. add the board, then the battery, then snap the back on

## buttons

| button | what it does |
| --- | --- |
| menu | check for a call now |
| menu, hold 2 seconds | log a call yourself, for when mom calls you |
| exit | say hi |
| wheel up / down | look through every screen |
| wheel, hold 3 seconds | play the whole story |

## make it yours

**change her mood.** run `setup.py` again with one of these:

| add this | what you get |
| --- | --- |
| nothing | the real thing. saves battery. |
| `--reel` | the story in fast-forward, for filming |
| `--fast` | every screen, 8 seconds each |
| `--sad` | just sad |

**change how fast she leaves.** edit `PACE` at the top of `board/code.py`. 2.0 = twice as slow.

**draw your own character.** swap the pictures in `art/bw` and `art/gray`. they're 400 × 300. keep the same names. `bw` is black and white only, `gray` uses 4 shades. the `_idle` ones are the blinks.

**change the case.** edit `case/case.py`, then run `python3 case/case.py`. it needs `pip install numpy trimesh manifold3d`.

after changing the code or the art, pack it up and send it to the board:

```
brew install mtools dosfstools
.venv/bin/pip install numpy pillow
.venv/bin/python build/pack_art.py art board
PATH="$PWD/.venv/bin:$PATH" sh build/build_fs.sh
.venv/bin/python setup/setup.py
```

**two things to check in `setup/setup.py`:**

- `UTC_OFFSET_HOURS` is -5 (new york). change it to yours so she sleeps at night, then run `setup.py --new`.
- `PANEL` is `v1.2`. change it to `v1.0` if you have the older board.

## if something's off

| problem | fix |
| --- | --- |
| it can't find the board | use the cable from the box, and quit chrome |
| it says "offline" | check your wi-fi. she catches up when it's back. |
| tapping does nothing | unlock your phone first, and hold its top edge on the heart |
| she doesn't react to a call | press menu, then check for a new row in the `mom-calls` feed |
| it won't stick | many steel fridge doors aren't magnetic. try the side. |

## test it

no board needed. this runs a pretend one. it takes a few minutes.

```
.venv/bin/pip install numpy pillow
.venv/bin/python tests/test_scenarios.py
```

## license

make one for yourself, change it, share it. **please don't sell it.**

her character, the art, the case and the tools are noncommercial. the board code is gpl 3.0. details in [LICENSE.md](LICENSE.md).

## credits

made by gazi. now go call your mom.

the screen commands follow [gxepd2](https://github.com/ZinggJM/GxEPD2) by jean-marc zingg. the libraries in `board/lib` are by adafruit (mit).
