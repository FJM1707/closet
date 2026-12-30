"""Browser test, run via tests/browser/run.sh (not collected by pytest)."""
import sys, time, json
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.actions.action_builder import ActionBuilder
from selenium.webdriver.common.actions.pointer_input import PointerInput
from selenium.webdriver.common.actions import interaction

B, OUT = sys.argv[1], sys.argv[2]
opts = webdriver.FirefoxOptions(); opts.add_argument("-headless")
d = webdriver.Firefox(options=opts); d.set_window_size(1180, 900)
ok = lambda cond, msg: print(("PASS " if cond else "FAIL ") + msg) or cond
results = []
try:
    d.get(B + "/login"); d.find_element(By.NAME, "password").send_keys("test-password-123")
    d.find_element(By.CSS_SELECTOR, "form.login button").click(); time.sleep(0.5)

    # --- body points: tap 6 points on the photo
    d.get(B + "/me/points"); time.sleep(0.5)
    img = d.find_element(By.ID, "points-img"); w, h = img.size["width"], img.size["height"]
    for fx, fy in [(0.33,0.17),(0.67,0.17),(0.31,0.5),(0.69,0.5),(0.42,0.92),(0.58,0.92)]:
        ActionChains(d).move_to_element_with_offset(img, int(fx*w - w/2), int(fy*h - h/2)).click().perform()
    results.append(ok(len(d.find_elements(By.CSS_SELECTOR, ".marker")) == 6, "six markers placed"))
    results.append(ok(d.find_element(By.ID, "save").is_enabled(), "save enabled after 6 taps"))
    d.find_element(By.ID, "undo").click()
    results.append(ok(not d.find_element(By.ID, "save").is_enabled(), "undo disables save"))
    ActionChains(d).move_to_element_with_offset(img, int(0.58*w - w/2), int(0.92*h - h/2)).click().perform()
    d.find_element(By.ID, "save").click(); time.sleep(0.8)
    results.append(ok("/dress" in d.current_url and "Body points saved" in d.page_source, "points saved, board opened"))

    # --- board
    stage = d.find_element(By.ID, "stage")
    results.append(ok(stage.size["height"] > 300, f"stage sized {stage.size}"))
    js = lambda s: d.execute_script(s)
    tray = lambda iid: d.find_element(By.CSS_SELECTOR, f'.tray-item[data-id="{iid}"]')
    tray(1).click(); time.sleep(0.6)
    L = js("var l=__board.layers()[0]; return {id:l.id,cx:l.cx,cy:l.cy,bw:l.bw,ready:!!l.aspect}")
    results.append(ok(L["ready"] and L["id"] == 1, "top placed on body"))
    results.append(ok(abs(L["cx"] - 450) < 40, f"top centred on shoulders (cx={L['cx']:.0f})"))
    results.append(ok(d.find_element(By.ID, "toolbar").is_displayed(), "toolbar shown for selection"))

    # bottom + shoes via category chips
    tray(3).click(); time.sleep(0.4)
    tray(4).click(); time.sleep(0.4)
    results.append(ok(js("return __board.layers().length") == 3, "top + bottom + shoes on board"))
    z = js("var o={}; __board.layers().forEach(function(l){o[l.cat]=l.z}); return o")
    results.append(ok(z["shoes"] < z["bottom"] < z["top"], f"default stacking {z}"))

    # swap top: second top replaces first
    tray(2).click(); time.sleep(0.4)
    ids = sorted(js("return __board.layers().map(function(l){return l.id})"))
    results.append(ok(ids == [2, 3, 4], f"new top replaced old one {ids}"))

    # drag the top by 60px with a mouse
    k = js("return __board.scale()")
    before = js("var l=__board.layers().filter(function(l){return l.id===2})[0]; return [l.cx,l.cy]")
    sx, sy = before[0]*k - stage.size["width"]/2, before[1]*k - stage.size["height"]/2
    ActionChains(d).move_to_element_with_offset(stage, int(sx), int(sy)).click_and_hold().move_by_offset(60, 30).release().perform()
    after = js("var l=__board.layers().filter(function(l){return l.id===2})[0]; return [l.cx,l.cy]")
    results.append(ok(abs((after[0]-before[0])*k - 60) < 4 and abs((after[1]-before[1])*k - 30) < 4,
                      f"drag moved top by {(after[0]-before[0])*k:.0f},{(after[1]-before[1])*k:.0f}px"))

    # two-finger pinch + twist with touch pointers
    sel = js("var s=__board.selected(); return [s.id, s.bw, s.rot, s.cx, s.cy]")
    cx, cy = sel[3]*k - stage.size["width"]/2, sel[4]*k - stage.size["height"]/2
    ab = ActionBuilder(d)
    f1 = ab.add_pointer_input(interaction.POINTER_TOUCH, "f1"); f2 = ab.add_pointer_input(interaction.POINTER_TOUCH, "f2")
    f1.create_pointer_move(origin=stage, x=int(cx-40), y=int(cy)); f2.create_pointer_move(origin=stage, x=int(cx+40), y=int(cy))
    f1.create_pointer_down(button=0); f2.create_pointer_down(button=0)
    for i in range(1, 6):
        f1.create_pointer_move(origin=stage, x=int(cx-40-8*i), y=int(cy-4*i), duration=40)
        f2.create_pointer_move(origin=stage, x=int(cx+40+8*i), y=int(cy+4*i), duration=40)
    f1.create_pointer_up(button=0); f2.create_pointer_up(button=0)
    try:
        ab.perform()
        s2 = js("var s=__board.selected(); return [s.id, s.bw, s.rot]")
        results.append(ok(s2[1] > sel[1]*1.3 and abs(s2[2]-sel[2]) > 5, f"pinch grew {s2[1]/sel[1]:.2f}x, twist {s2[2]-sel[2]:.1f}deg"))
    except Exception as e:
        print("SKIP pinch: driver can't send touch", type(e).__name__)

    # transparent-pixel hit test: a point inside the top's box but off its shape picks the layer below
    # Put the T-shirt's empty lower-left corner (below the sleeve) over the trousers' centre.
    probe = js("""var t=__board.layers().filter(function(l){return l.cat==='top'})[0], p=__board.layers().filter(function(l){return l.cat==='bottom'})[0];
      var px=p.cx+(0.3-0.5)*p.bw, py=p.cy+(0.3-0.5)*p.bw*p.aspect;  /* upper left leg */
      t.rot=0; t.cx = px - (0.12-0.5)*t.bw; t.cy = py - (0.8-0.5)*t.bw*t.aspect;
      var k=__board.scale(); var under=__board.hit(px*k, py*k);
      var torso=__board.hit((t.cx)*k, (t.cy + 0.3*t.bw*t.aspect)*k);
      return [under && under.cat, torso && torso.cat];""")
    print("   probe:", probe)
    results.append(ok(probe == ["bottom", "top"], "tap on top's transparent area reaches the trousers; torso still picks top"))

    # toolbar: send top back below bottom
    js("__board.layers().forEach(function(){}); ")
    tz = lambda: js("var o={}; __board.layers().forEach(function(l){o[l.cat]=l.z}); return o")
    d.find_element(By.CSS_SELECTOR, '[data-action="back"]').click()
    zz = tz(); results.append(ok(zz["top"] < zz["bottom"], f"Back moved top below trousers {zz}"))
    d.find_element(By.CSS_SELECTOR, '[data-action="forward"]').click()

    # dress removes top and bottom
    tray(5).click(); time.sleep(0.4)
    cats = sorted(js("return __board.layers().map(function(l){return l.cat})"))
    results.append(ok(cats == ["dress", "shoes"], f"dress replaced top+bottom {cats}"))
    # Style me puts a whole outfit on; Save reports back
    d.find_element(By.ID, "style-me").click(); time.sleep(1.5)
    note = d.find_element(By.ID, "style-note").text
    n = js("return __board.layers().filter(function(l){return !!l.aspect}).length")
    results.append(ok(n >= 2 and (":" in note or "Add" in note), f"Style me dressed {n} pieces: {note[:60]}"))
    d.find_element(By.ID, "save-look").click(); time.sleep(1)
    note = d.find_element(By.ID, "style-note").text
    results.append(ok("Saved" in note or "Add" in note or "Put on" in note, f"Save answered: {note[:60]}"))
    results.append(ok(d.execute_script("return document.querySelectorAll('.tray-item.on').length") == n, "closet marks worn pieces"))
    d.save_screenshot(OUT + "/board-landscape.png")

    # reload restores the board
    before_reload = sorted(js("return __board.layers().filter(function(l){return !!l.aspect}).map(function(l){return l.id})"))
    d.refresh(); time.sleep(1)
    after_reload = sorted(js("return __board.layers().filter(function(l){return !!l.aspect}).map(function(l){return l.id})"))
    results.append(ok(before_reload == after_reload, "board restored after reload"))

    # portrait iPad
    d.set_window_size(820, 1180); time.sleep(0.6)
    st = d.find_element(By.ID, "stage").size
    results.append(ok(st["height"] > 400, f"portrait stage {st}"))
    results.append(ok(d.execute_script("return document.documentElement.scrollWidth <= window.innerWidth"), "no sideways scroll"))
    d.save_screenshot(OUT + "/board-portrait.png")
finally:
    d.quit()
print("ALL PASS" if all(results) else "SOME FAILED")
