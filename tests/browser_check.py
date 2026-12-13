"""Optional headless UI regression check, using only the synthetic demo and a temporary profile."""
from pathlib import Path
import os
import sys
from tempfile import TemporaryDirectory
import threading
from playwright.sync_api import sync_playwright,expect

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from server import create_server


def test_session(tmp, url, pw):
    executable=os.getenv("CADENCE_TEST_BROWSER")
    browser=pw.chromium.launch(executable_path=executable,headless=True,args=['--mute-audio'])
    page=browser.new_page(viewport=dict(width=1250,height=820))
    errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.on("pageerror", lambda e:print("SCRIPT", e, flush=True))
    page.on("response",lambda r:print(r.status, r.url.split("/")[-1], flush=True) if ".wav" in r.url else None)
    page.goto(url)
    page.set_default_timeout(10000)
    expect(page.locator(".measure")).to_have_count(8)
    page.locator(".measure").nth(1).click()
    expect(page.locator("#current")).to_have_text("0:02")
    page.locator("#loop").click()
    page.locator(".measure").nth(3).click(modifiers=["Shift"])
    expect(page.locator(".repeating")).to_have_count(3)
    page.locator("#loop").click()
    page.locator("#restart").click()
    expect(page.locator("#current")).to_have_text("0:00")
    page.locator("#play").click()
    expect(page.locator("#current")).to_have_text("0:01")
    page.locator("#play").click()
    page.locator("[data-part=bass]").click()
    page.click("#edit")
    page.locator(".record select").first.select_option("42")
    page.click("#apply")
    expect(page.locator("#undo")).to_be_enabled()
    page.click("#undo")
    expect(page.locator("#redo")).to_be_enabled()
    page.click("#redo")
    expect(page.locator("#undo")).to_be_enabled()
    page.click("#adjust")
    page.fill("#songTitle","Evening trio")
    page.click("#apply")
    expect(page.locator("#title")).to_have_text("Evening trio")
    page.set_viewport_size(dict(width=955,height=680))
    expect(page.locator(".measure")).to_have_count(8)
    with page.expect_download() as saved: page.click("#save")
    filename=tmp/"demo.cadence"
    saved.value.save_as(filename)
    assert filename.read_bytes()[:8]==b"CADENCE\0"
    page.set_input_files("#projectFile",str(filename))
    expect(page.locator("#demo")).to_be_visible()
    expect(page.locator("#title")).to_have_text("Evening trio")
    page.click("[data-part=bass]")
    page.click("#edit")
    expect(page.locator(".record select").first).to_have_value("42")
    page.click("#cancel")
    page.click("#demo")
    expect(page.locator("#title")).to_have_text("Harbor Lights")
    expect(page.locator(".measure")).to_have_count(8)
    page.locator(".page").first.evaluate("e=>e.decode()")
    page.set_viewport_size(dict(width=1240,height=820))
    if os.getenv("CADENCE_PREVIEW"):
        expect(page.locator("#toast")).to_be_hidden(timeout=8000)
        page.mouse.move(1,1)
        page.screenshot(path=os.getenv("CADENCE_PREVIEW"))
    assert not errors,errors
    browser.close()
    print("Playback, navigation, loop, edit, undo and redo, save and reopen passed.")


if __name__=="__main__":
    with TemporaryDirectory() as folder, sync_playwright() as pw:
        server=create_server(Path(folder))
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            test_session(Path(folder),server.origin+server.prefix,pw)
        finally:
            server.shutdown()
            server.server_close()
            server.studio.renderer.shutdown()
