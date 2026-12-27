import Dispatch
import Foundation
import PlatformServices

public protocol PortalBus: AnyObject {
    var uniqueName: String { get }
    func onResponse(handle: String, _ handler: @escaping (PortalFileChooserResponse) -> Void) -> PlatformObservation
    func onServiceLoss(_ handler: @escaping () -> Void) -> PlatformObservation
    func send(_ request: PortalFileChooserRequest, reply: @escaping (_ handle: String?) -> Void)
    func close(handle: String)
}

public typealias PortalFilePanels = DesktopFilePanels

public extension DesktopFilePanels {
    convenience init(bus: PortalBus?, deliver: @escaping (@escaping () -> Void) -> Void = { DispatchQueue.main.async(execute: $0) }) {
        self.init(bus: bus, deliver: deliver, mimeType: LinuxFileIcons.mimeType(forExtension:), filenameExtension: LinuxFileIcons.filenameExtension(forMIMEType:))
    }

    internal convenience init(bus: PortalBus?, dialog: DesktopFileDialog = DesktopFileDialog(), deliver: @escaping (@escaping () -> Void) -> Void,
                              mimeType: @escaping (String) -> String?, filenameExtension: @escaping (String) -> String?) {
        func start<Value>(_ request: PortalFileChooserRequest, token: String, panel: DesktopFilePanel<Value>,
                          result: @escaping (PortalFileChooserResponse) -> PlatformPanelResult<Value>) {
            func showDialog() {
                guard panel.isOpen, let cancel = dialog.show(request, completion: { panel.complete(result($0)) }) else { return panel.complete(.failed) }
                panel.setCancelHandler(cancel)
            }
            guard let bus else { return showDialog() }
            runPortalRequest(
                panel: panel,
                expectedHandle: PortalFileChooserRequest.handlePath(sender: bus.uniqueName, token: token),
                onResponse: bus.onResponse,
                onServiceLoss: bus.onServiceLoss,
                send: { bus.send(request, reply: $0) },
                close: bus.close,
                mapResponse: result,
                unavailable: showDialog
            )
        }
        self.init(
            deliver: deliver,
            observeParentClose: { ($0 as? PortalParentWindow)?.observeClose($1) },
            mimeType: mimeType,
            filenameExtension: filenameExtension,
            startOpen: { req, host, panel in
                let token = PortalFileChooserRequest.makeToken(), portal = PortalFileChooserRequest(open: req, host: host, token: token)
                start(portal, token: token, panel: panel) { $0.files(for: portal) }
            },
            startSave: { req, host, panel in
                let token = PortalFileChooserRequest.makeToken(), portal = PortalFileChooserRequest(save: req, host: host, token: token)
                start(portal, token: token, panel: panel) { $0.file(for: portal) }
            }
        )
    }
}

func runPortalRequest<Response, Value>(
    panel: DesktopFilePanel<Value>,
    expectedHandle: String,
    onResponse: @escaping (String, @escaping (Response) -> Void) -> PlatformObservation,
    onServiceLoss: @escaping (@escaping () -> Void) -> PlatformObservation,
    send: (@escaping (String?) -> Void) -> Void,
    close: ((String) -> Void)? = nil,
    mapResponse: @escaping (Response) -> PlatformPanelResult<Value>,
    failure: PlatformPanelResult<Value> = .failed,
    unavailable: (() -> Void)? = nil
) {
    let lock = NSLock()
    var active: String? = expectedHandle
    var registered = false
    func replace(_ handle: String, with next: String? = nil) -> Bool {
        lock.withLock {
            guard active == handle else { return false }
            active = next
            return true
        }
    }
    let loss = onServiceLoss { [weak panel] in
        let interrupted = lock.withLock {
            defer { active = nil }
            return registered && active != nil
        }
        if interrupted { panel?.complete(failure) }
    }
    panel.keep(loss)
    let fallback = unavailable ?? { panel.complete(failure) }
    let connected = lock.withLock {
        registered = true
        return active != nil
    }
    guard connected else {
        loss.cancel()
        return fallback()
    }
    func listen(_ handle: String) -> PlatformObservation {
        onResponse(handle) { [weak panel] response in
            guard let panel, replace(handle), panel.isOpen else { return }
            panel.complete(mapResponse(response))
        }
    }
    let response = listen(expectedHandle)
    panel.keep(response)
    guard panel.isOpen else { return }
    send { handle in
        if let handle {
            if handle != expectedHandle, replace(expectedHandle, with: handle), panel.isOpen {
                response.cancel()
                panel.keep(listen(handle))
            }
            if let close {
                panel.setCancelHandler { close(handle) }
            }
        } else if replace(expectedHandle) {
            response.cancel()
            loss.cancel()
            fallback()
        }
    }
}
