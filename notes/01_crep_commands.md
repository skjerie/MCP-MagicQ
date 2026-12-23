# CREP commands accepted through OSC `/rpc` (from the MagicQ 1.9.9 manual, p.473-477)

Send as OSC `/rpc` with one string argument. One command per message. Spaces ignored.

## Playback commands (letters)
| cmd | meaning |
|---|---|
| `nA` | activate playback n |
| `nR` / `n,tR` | release (with time t s) |
| `nT` / `nU` | test (activate at 100%) / un-test (release 0%) |
| `nG` | GO |
| `nS` | stop / go back |
| `nB` / `nF` | fast back / fast forward (no fade) |
| `n,levelL` | fader level 0..100 |
| `n,cue,decJ` | jump to cue; cue 2.5 = `n,2,50J` |
| `pP` | change page (0 = next) |
| `ch,levelI` | set DMX intensity channel |
PC supports PB1..PB10 only.

## Programming commands (`<n>H`)
| cmd | meaning |
|---|---|
| `01,start[,end]H` | select heads | `02,...H` deselect heads | `03H` deselect all |
| `04,gH` | select ONE group - REPLACES the selection (several 04 in a row keep only the last). For several groups use the web remote command line `remote.html?ans=GP1%2B2%2B3` (= `select_groups`) |
| `05,level[,time]H` | intensity of selected heads |
| `06,attr,value[,time]H` | set attribute | `07`/`08` increase / decrease |
| `09H` | clear programmer |
| `10,idH` `11,idH` `12,idH` | include position / colour / beam palette |
| `13,cueH` | include cue |
| `19H` | update |
| `20,idH` `21,idH` `22,idH` | **record** position / colour / beam palette |
| `23,cueH` | record cue into cue store (does not always bump the store — prefer 200) |
| `30H`/`31H`/`32H` | next / previous / all heads |
| `40H` locate · `41H` lamp on · `42H` lamp off · `43H` reset |
| `71,stateH` | remote trigger |
| `80,qH` / `81,qH` | test / untest cue |
| `82,cs[,level,cue]H` / `83,csH` | test / untest cue stack |
| `200,pb[,cue]H` | **record** programmer into playback (next free cue or given cue id) |
| `201` replace · `202` merge · `203` remove (same args) |
| `210`–`213` | snapshot record variants (DMX input) |
**Never allowed here:** 90 save, 91 load, 92/93 import, 94 shutdown, 112/911/999 emergency.

## Attribute numbers (06/07/08)
Intensity 0 · Shutter 2 · Iris 3 · Pan 4 · Tilt 5 · Col1 6 · Col2 7 · Gobo1 8 · Gobo2 9 · Rotate1 10 · Rotate2 11 · Focus 12 · Zoom 13 ·
FX1 14 · FX2 15 · Cyan 16 · Magenta 17 · Yellow 18 · Colmix 19 · Col3 26 · Col4 27 · Gobo3 28 · Gobo4 29 · Frost1 32 · Frost2 33 · Pos1..6 46..51.

## OSC built-ins
`/pb/n` level · `/pb/n/go|pause|release|flash` · `/pb/n/<cue>` jump · `/exec/page/item` · `/dbo` (0 = blackout ON, non-zero = OFF) ·
`/feedback/pb+exec` (state back on UDP 9000) · `/feedback/off` · console keys `/GRP /POS /COL /BEAM /CLR /LOC /HGH ...`.
