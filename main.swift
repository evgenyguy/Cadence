import Cocoa
import PDFKit
import UniformTypeIdentifiers
import WebKit

private final class LocalDownloads: NSObject, URLSessionTaskDelegate {
    // Prepare a complete file on the destination volume before publishing it.
    // The download delegate runs off the main thread, including this disk copy.
    static func save(_ download: URL, at target: URL, replacing: Bool) throws {
        let files = FileManager.default
        let directory = try files.url(for: .itemReplacementDirectory, in: .userDomainMask,
                                      appropriateFor: target, create: true)
        defer { try? files.removeItem(at: directory) }
        let staged = directory.appendingPathComponent(target.lastPathComponent)
        try files.copyItem(at: download, to: staged)
        if replacing && files.fileExists(atPath: target.path) {
            _ = try files.replaceItemAt(target, withItemAt: staged)
        } else {
            try files.moveItem(at: staged, to: target)
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

@MainActor
private final class Studio: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    private let files = FileManager.default
    private let projectType = UTType(exportedAs: "org.cadence.localstudio.project", conformingTo: .data)
    private let recorder = Recorder()
    private let exitSignal = DispatchSemaphore(value: 0)
    private let downloads = URLSession(configuration: .ephemeral, delegate: LocalDownloads(), delegateQueue: nil)
    private var window: NSWindow!
    private var page: WKWebView!
    private var worker: Process?
    private var base: URL?
    private var session: URL?
    private var startup = Data()
    private var diagnostic = ""
    private var closing = false
    private var recording = false
    private var stopping = false
    private var exporting = false
    private var dirty = false
    private var active = false
    private var closeConfirmed = false

    private var recordingURL: URL { session!.appendingPathComponent("capture.wav") }

    func applicationDidFinishLaunching(_ notification: Notification) {
        setupMenus()
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.mediaTypesRequiringUserActionForPlayback = []
        config.userContentController.add(self, name: "cadence")
        page = WKWebView(frame: .zero, configuration: config)
        page.navigationDelegate = self
        page.uiDelegate = self
        let screen = NSScreen.main?.visibleFrame.size ?? NSSize(width: 1230, height: 870)
        let size = NSSize(width: min(1230, screen.width), height: min(840, screen.height - 30))
        window = NSWindow(contentRect: NSRect(origin: .zero, size: size),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.title = "Cadence"
        window.contentMinSize = NSSize(width: 940, height: 650)
        window.contentView = page
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate()
        do {
            try launchServer()
        } catch {
            fatalAlert("Could not start the local music engine. " + error.localizedDescription)
        }
    }

    private func setupMenus() {
        let bar = NSMenu()
        NSApp.mainMenu = bar
        func menu(_ title: String) -> NSMenu {
            let item = NSMenuItem()
            bar.addItem(item)
            let result = NSMenu(title: title)
            item.submenu = result
            return result
        }
        let app = menu("Cadence")
        app.addItem(withTitle: "About Cadence", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "Hide Cadence", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: "Hide Others", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
            .keyEquivalentModifierMask = [.command, .option]
        app.addItem(withTitle: "Show All", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "Quit Cadence", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let file = menu("File")
        file.addItem(withTitle: "Open Audio or Project…", action: #selector(openAudio), keyEquivalent: "o").target = self
        file.addItem(withTitle: "Save Project…", action: #selector(saveProject), keyEquivalent: "s").target = self
        file.addItem(withTitle: "Print…", action: #selector(printScore), keyEquivalent: "p").target = self
        file.addItem(.separator())
        file.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        let edit = menu("Edit")
        edit.addItem(withTitle: "Undo", action: #selector(undoEdit), keyEquivalent: "z").target = self
        let redo = edit.addItem(withTitle: "Redo", action: #selector(redoEdit), keyEquivalent: "z")
        redo.keyEquivalentModifierMask = [.command, .shift]
        redo.target = self
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        let windows = menu("Window")
        windows.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windows.addItem(withTitle: "Zoom", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        NSApp.windowsMenu = windows
    }

    @objc private func openAudio() { emit(["type": "open"]) }
    @objc private func saveProject() { emit(["type": "saveProject"]) }
    @objc private func printScore() { emit(["type": "print"]) }
    @objc private func undoEdit() { history("undo") }
    @objc private func redoEdit() { history("redo") }

    private func history(_ command: String) {
        let action = NSSelectorFromString(command + ":")
        guard NSApp.keyWindow === window, trusted(page.url) else {
            NSApp.sendAction(action, to: nil, from: self)
            return
        }
        // Preserve AppKit's own undo stack while typing in an editor field.
        page.evaluateJavaScript("Boolean(document.activeElement?.matches('input,textarea') || document.activeElement?.isContentEditable)") {
            [weak self] result, error in
            guard let self, error == nil else { return }
            if result as? Bool == true {
                NSApp.sendAction(action, to: nil, from: self)
            } else {
                self.emit(["type": command])
            }
        }
    }

    private func launchServer() throws {
        guard let resources = Bundle.main.resourceURL else { throw CocoaError(.fileNoSuchFile) }
        let root = resources.appendingPathComponent("engine")
        let directory = files.temporaryDirectory.appendingPathComponent("Cadence-" + UUID().uuidString)
        try files.createDirectory(at: directory, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        session = directory
        let task = Process()
        task.currentDirectoryURL = root
        task.executableURL = resources.appendingPathComponent("runtime/bin/python3")
        task.arguments = ["-E", "-s", "-B", "-u", "server.py", "--parent", String(getpid()), "--session", directory.path]
        let output = Pipe()
        let errors = Pipe()
        task.standardOutput = output
        task.standardError = errors
        output.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil }
            else { DispatchQueue.main.async { self?.receiveAddress(data) } }
        }
        errors.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil }
            else {
                DispatchQueue.main.async {
                    guard let self else { return }
                    self.diagnostic = String((self.diagnostic + String(decoding: data, as: UTF8.self)).suffix(1000))
                }
            }
        }
        task.terminationHandler = { [weak self, exitSignal] _ in
            exitSignal.signal()
            DispatchQueue.main.async {
                guard let self, !self.closing else { return }
                self.fatalAlert("The local music engine stopped. Reopen Cadence to try again.\n\n" + self.diagnostic)
            }
        }
        try task.run()
        worker = task
        DispatchQueue.main.asyncAfter(deadline: .now() + 60) { [weak self] in
            guard let self, self.base == nil, !self.closing else { return }
            self.fatalAlert("The local music engine did not start in time.\n\n" + self.diagnostic)
        }
    }

    private func receiveAddress(_ bytes: Data) {
        guard !closing, base == nil else { return }
        startup.append(bytes)
        guard let newline = startup.firstIndex(of: 10) else {
            if startup.count > 2048 { fatalAlert("Invalid response from the local engine.") }
            return
        }
        let line = String(decoding: startup[..<newline], as: UTF8.self)
        guard line.wholeMatch(of: #/http:\/\/127\.0\.0\.1:[0-9]{1,5}\/[a-zA-Z0-9_-]+\//#) != nil,
              let address = URL(string: line), let port = address.port, (1...65535).contains(port) else {
            return fatalAlert("The local engine did not return a valid session address.")
        }
        base = address
        page.load(URLRequest(url: address))
    }

    private func trusted(_ url: URL?) -> Bool {
        guard let base, let url, !closing else { return false }
        return url.standardized.absoluteString.hasPrefix(base.absoluteString)
    }

    private func trusted(_ frame: WKFrameInfo) -> Bool {
        let origin = frame.securityOrigin
        return frame.isMainFrame && origin.protocol == "http" && origin.host == "127.0.0.1"
            && origin.port == base?.port && trusted(frame.request.url) && trusted(page.url)
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
        decisionHandler(action.targetFrame?.isMainFrame == true && trusted(action.request.url) ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping @MainActor (WKNavigationResponsePolicy) -> Void) {
        guard response.isForMainFrame, trusted(response.response.url),
              (response.response as? HTTPURLResponse)?.statusCode == 200 else {
            decisionHandler(.cancel)
            return fatalAlert("The local engine did not return the Cadence interface.")
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { fatalAlert(error.localizedDescription) }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { fatalAlert(error.localizedDescription) }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        fatalAlert("The Cadence window stopped responding. Reopen the app to try again.")
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor ([URL]?) -> Void) {
        guard trusted(frame) else { return completionHandler(nil) }
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = false
        panel.allowedContentTypes = [projectType, .audio] + ["wav", "mp3", "flac", "aiff", "m4a", "aac", "ogg", "webm", "opus", "mp4"]
            .compactMap { UTType(filenameExtension: $0) }
        panel.beginSheetModal(for: window) { response in
            completionHandler(response == .OK ? panel.urls : nil)
        }
    }

    private func emit(_ event: [String: Any]) {
        guard trusted(page.url) else { return }
        page.callAsyncJavaScript("window.cadenceEvent?.(payload)", arguments: ["payload": event],
                                 in: nil, in: .page, completionHandler: nil)
    }

    private func report(_ message: String) { emit(["type": "error", "message": message]) }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "cadence", message.webView === page, trusted(message.frameInfo),
              let body = message.body as? [String: Any], let action = body["action"] as? String else { return }
        switch action {
        case "state":
            guard let changed = body["dirty"] as? Bool, let busy = body["active"] as? Bool,
                  let title = body["title"] as? String else { return }
            dirty = changed
            active = busy
            window.isDocumentEdited = dirty
            let name = title.prefix(100).split(whereSeparator: { $0.isNewline }).joined(separator: " ")
            window.title = name.isEmpty ? "Cadence" : name + " | Cadence"
        case "record":
            guard let source = body["source"] as? String, ["mic", "system"].contains(source) else {
                return report("Invalid recording source.")
            }
            beginRecording(source)
        case "stop", "discard":
            stopRecording(discard: action == "discard")
        case "save", "print":
            guard let path = body["path"] as? String,
                  path == "export/all.cadence" || path.wholeMatch(of: #/export\/(all|drums|bass|piano|guitar|vocals|other)\.(pdf|mid|musicxml|wav)/#) != nil,
                  action != "print" || path.hasSuffix(".pdf") else {
                return report("Invalid export path.")
            }
            export(path, filename: body["filename"] as? String, printFile: action == "print")
        default: break
        }
    }

    private func beginRecording(_ source: String) {
        guard !recording else { return report("A recording is already in progress.") }
        try? files.removeItem(at: recordingURL)
        recording = true
        recorder.start(source: source, url: recordingURL, onLevel: { [weak self] level, seconds, note in
            guard let self, !self.closing else { return }
            self.emit(["type": "level", "level": level, "seconds": seconds, "note": note])
            if seconds >= 899 { self.stopRecording(discard: false) }
        }, onError: { [weak self] error in
            guard let self else { return }
            self.recording = false
            try? self.files.removeItem(at: self.recordingURL)
            self.report(error)
        })
    }

    private func stopRecording(discard: Bool) {
        guard !stopping else { return }
        guard recording else {
            if discard {
                try? files.removeItem(at: recordingURL)
                emit(["type": "discarded"])
            } else { report("There is no active recording.") }
            return
        }
        stopping = true
        recorder.stop { [weak self] error in
            guard let self else { return }
            self.recording = false
            self.stopping = false
            if discard || error != nil { try? self.files.removeItem(at: self.recordingURL) }
            if discard { self.emit(["type": "discarded"]) }
            else if let error { self.report(error) }
            else { self.emit(["type": "recorded"]) }
        }
    }

    private func export(_ path: String, filename: String?, printFile: Bool) {
        guard !exporting, let base, let session else { return report("Another export is in progress.") }
        exporting = true
        let source = base.appendingPathComponent(path)
        if printFile {
            let pdf = session.appendingPathComponent(UUID().uuidString).appendingPathExtension("pdf")
            download(source, to: pdf, printFile: true)
            return
        }

        let panel = NSSavePanel()
        let ext = source.pathExtension
        if let type = ext == "cadence" ? projectType : UTType(filenameExtension: ext) {
            panel.allowedContentTypes = [type]
        }
        panel.isExtensionHidden = false
        let stem = ((filename ?? "Cadence") as NSString).lastPathComponent as NSString
        let name = stem.deletingPathExtension.replacingOccurrences(of: ":", with: "-")
        panel.nameFieldStringValue = (name.isEmpty ? "Cadence" : name) + "." + ext
        panel.beginSheetModal(for: window) { [weak self] response in
            guard let self, !self.closing else { return }
            guard response == .OK, let target = panel.url else {
                self.exporting = false
                self.emit(["type": "done", "saved": false, "project": ext == "cadence"])
                return
            }
            guard target.pathExtension.lowercased() == ext else {
                self.exporting = false
                return self.report("Keep the ." + ext + " extension when saving.")
            }
            self.download(source, to: target, printFile: false)
        }
    }

    private func download(_ source: URL, to destination: URL, printFile: Bool) {
        let replacing = files.fileExists(atPath: destination.path)
        let request = URLRequest(url: source, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 360)
        downloads.downloadTask(with: request) { [weak self] tempURL, response, error in
            do {
                if let error { throw error }
                guard let tempURL, let response = response as? HTTPURLResponse, response.url == source,
                      response.statusCode == 200, response.expectedContentLength > 0,
                      let size = try tempURL.resourceValues(forKeys: [.fileSizeKey]).fileSize,
                      Int64(size) == response.expectedContentLength else {
                    throw CocoaError(.fileReadUnknown)
                }
                if printFile {
                    try FileManager.default.moveItem(at: tempURL, to: destination)
                } else {
                    try LocalDownloads.save(tempURL, at: destination, replacing: replacing)
                }
                DispatchQueue.main.async {
                    guard let self, !self.closing else { return }
                    defer { self.exporting = false }
                    if printFile {
                        self.presentPrint(destination)
                    } else {
                        self.emit(["type": "done", "saved": true, "project": source.pathExtension == "cadence"])
                    }
                }
            } catch {
                DispatchQueue.main.async {
                    self?.exporting = false
                    let message = printFile ? "Could not prepare the print preview. " : "Could not save this file. "
                    self?.report(message + error.localizedDescription)
                }
            }
        }.resume()
    }

    private func presentPrint(_ file: URL) {
        defer { try? files.removeItem(at: file) }
        guard let document = PDFDocument(url: file), document.pageCount > 0,
              let printJob = document.printOperation(for: .shared, scalingMode: .pageScaleDownToFit, autoRotate: true) else {
            return report("Could not open the score for printing.")
        }
        printJob.showsPrintPanel = true
        printJob.showsProgressPanel = true
        printJob.run()
        emit(["type": "done"])
    }

    private func confirmQuit() -> Bool {
        let busy = active || recording || stopping || exporting
        guard !closing, !closeConfirmed, dirty || busy else { return true }
        let alert = NSAlert()
        alert.messageText = "Quit Cadence?"
        if busy {
            alert.informativeText = "Quitting will stop the current task. Unsaved recordings and edits will be lost."
        } else {
            alert.informativeText = "This project has unsaved changes. Keep working and choose Save Project to keep them."
        }
        alert.addButton(withTitle: "Keep Working")
        alert.addButton(withTitle: dirty ? "Quit Without Saving" : "Stop and Quit").hasDestructiveAction = true
        return alert.runModal() == .alertSecondButtonReturn
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        guard sender === window else { return true }
        closeConfirmed = confirmQuit()
        return closeConfirmed
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        confirmQuit() ? .terminateNow : .terminateCancel
    }

    private func fatalAlert(_ message: String) {
        guard !closing else { return }
        shutdown()
        let alert = NSAlert()
        alert.messageText = "Cadence could not continue"
        alert.informativeText = message
        alert.addButton(withTitle: "Quit")
        alert.runModal()
        NSApp.terminate(nil)
    }

    private func shutdown() {
        guard !closing else { return }
        closing = true
        page.configuration.userContentController.removeScriptMessageHandler(forName: "cadence")
        page.stopLoading()
        if recording && !stopping { recorder.stop { _ in } }
        downloads.invalidateAndCancel()
        if let worker, worker.isRunning {
            worker.terminate()
            if exitSignal.wait(timeout: .now() + 1) == .timedOut, worker.isRunning {
                kill(worker.processIdentifier, SIGKILL)
                _ = exitSignal.wait(timeout: .now() + 1)
            }
        }
        if let session { try? files.removeItem(at: session) }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationWillTerminate(_ notification: Notification) { shutdown() }
}

MainActor.assumeIsolated {
    let app = NSApplication.shared
    let studio = Studio()
    app.setActivationPolicy(.regular)
    app.delegate = studio
    withExtendedLifetime(studio) { app.run() }
}
