import SwiftUI
import UIKit
import WebKit

struct WebViewContainer: UIViewRepresentable {
    @ObservedObject var appState: AppState

    func makeCoordinator() -> Coordinator {
        Coordinator(appState: appState)
    }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.allowsInlineMediaPlayback = true

        let controller = WKUserContentController()
        controller.add(context.coordinator, name: "purepath")
        controller.addUserScript(makeBridgeScript(token: appState.appToken))
        config.userContentController = controller

        let webView = WKWebView(frame: .zero, configuration: config)
        webView.navigationDelegate = context.coordinator
        webView.isOpaque = false
        webView.backgroundColor = UIColor(red: 0.043, green: 0.047, blue: 0.063, alpha: 1.0)
        webView.scrollView.backgroundColor = webView.backgroundColor
        webView.scrollView.bounces = true

        context.coordinator.webView = webView
        context.coordinator.lastLoadedServer = appState.serverURLString
        context.coordinator.lastLoadedToken = appState.appToken
        context.coordinator.lastRoute = appState.route
        context.coordinator.lastInterceptNonce = appState.pendingInterceptCommand?.nonce

        webView.load(URLRequest(url: appState.webEntryURL, timeoutInterval: 15))
        return webView
    }

    func updateUIView(_ webView: WKWebView, context: Context) {
        let coordinator = context.coordinator

        if coordinator.lastLoadedToken != appState.appToken {
            coordinator.lastLoadedToken = appState.appToken
            let contentController = webView.configuration.userContentController
            contentController.removeAllUserScripts()
            contentController.addUserScript(makeBridgeScript(token: appState.appToken))
            let encoded = jsStringLiteral(appState.appToken)
            webView.evaluateJavaScript("window.PurePath && window.PurePath.setToken(\(encoded));", completionHandler: nil)
        }

        if coordinator.lastLoadedServer != appState.serverURLString {
            coordinator.lastLoadedServer = appState.serverURLString
            coordinator.lastRoute = appState.route
            webView.load(URLRequest(url: appState.webEntryURL, timeoutInterval: 15))
            return
        }

        if let pending = appState.pendingInterceptCommand, pending.nonce != coordinator.lastInterceptNonce {
            coordinator.lastInterceptNonce = pending.nonce
            coordinator.lastRoute = appState.route
            if coordinator.didFinishInitialLoad {
                let encodedApp = jsStringLiteral(pending.appName)
                webView.evaluateJavaScript("window.PurePath && window.PurePath.openIntercept(\(encodedApp));", completionHandler: nil)
            } else {
                webView.load(URLRequest(url: appState.webEntryURL, timeoutInterval: 15))
            }
            return
        }

        if coordinator.lastRoute != appState.route {
            coordinator.lastRoute = appState.route
            if appState.route == .sos {
                if coordinator.didFinishInitialLoad {
                    webView.evaluateJavaScript("typeof switchTab === 'function' && switchTab('sos');", completionHandler: nil)
                } else {
                    webView.load(URLRequest(url: appState.webEntryURL, timeoutInterval: 15))
                }
            } else if appState.route == .dashboard && coordinator.didFinishInitialLoad {
                webView.evaluateJavaScript("window.PurePath && window.PurePath.closeIntercept();", completionHandler: nil)
            }
        }
    }

    static func dismantleUIView(_ uiView: WKWebView, coordinator: Coordinator) {
        uiView.configuration.userContentController.removeScriptMessageHandler(forName: "purepath")
    }

    private func makeBridgeScript(token: String) -> WKUserScript {
        let encodedToken = jsStringLiteral(token)
        let source = """
        window.__PUREPATH_NATIVE__ = true;
        window.__PUREPATH_NATIVE_BUILD__ = 2;
        window.__PUREPATH_TOKEN__ = \(encodedToken);
        """
        return WKUserScript(source: source, injectionTime: .atDocumentStart, forMainFrameOnly: true)
    }

    private func jsStringLiteral(_ value: String) -> String {
        guard let data = try? JSONSerialization.data(withJSONObject: [value]),
              let raw = String(data: data, encoding: .utf8),
              raw.count >= 2 else {
            return "\"\""
        }
        return String(raw.dropFirst().dropLast())
    }

    final class Coordinator: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
        private let appState: AppState
        weak var webView: WKWebView?
        var lastLoadedServer: String = ""
        var lastLoadedToken: String = ""
        var lastRoute: PurePathRoute = .dashboard
        var lastInterceptNonce: UUID?
        var didFinishInitialLoad: Bool = false

        init(appState: AppState) {
            self.appState = appState
        }

        func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
            guard message.name == "purepath",
                  let dict = message.body as? [String: Any],
                  let type = dict["type"] as? String else {
                return
            }

            Task { @MainActor in
                switch type {
                case "saveToken":
                    if let token = dict["token"] as? String {
                        appState.saveToken(token)
                        lastLoadedToken = appState.appToken
                    }
                case "clearToken":
                    appState.saveToken("")
                    lastLoadedToken = ""
                case "openSetup":
                    appState.isShowingSetup = true
                case "interceptChoice":
                    if let choice = dict["choice"] as? String, choice == "god" {
                        HapticFeedback.trigger(kind: "notification", style: "success")
                    }
                case "haptic":
                    let kind = (dict["kind"] as? String) ?? "impact"
                    let style = (dict["style"] as? String) ?? "light"
                    HapticFeedback.trigger(kind: kind, style: style)
                case "openApp":
                    let primaryRaw = (dict["url"] as? String) ?? ""
                    let fallbackRaw = (dict["fallbackUrl"] as? String) ?? ""
                    let fallbackURL = URL(string: fallbackRaw)
                    if let primaryURL = URL(string: primaryRaw) {
                        UIApplication.shared.open(primaryURL, options: [:]) { success in
                            if !success, let fallbackURL {
                                DispatchQueue.main.async {
                                    UIApplication.shared.open(fallbackURL)
                                }
                            }
                        }
                    } else if let fallbackURL {
                        UIApplication.shared.open(fallbackURL)
                    }
                default:
                    break
                }
            }
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            Task { @MainActor in
                didFinishInitialLoad = true
                appState.isWebOffline = false
                if let pending = appState.pendingInterceptCommand, pending.nonce == lastInterceptNonce, appState.isInterceptActive {
                    let encoded = (try? JSONSerialization.data(withJSONObject: [pending.appName]))
                        .flatMap { String(data: $0, encoding: .utf8) }
                        .map { String($0.dropFirst().dropLast()) } ?? "\"\""
                    webView.evaluateJavaScript("window.PurePath && window.PurePath.openIntercept(\(encoded));", completionHandler: nil)
                }
            }
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            handleLoadFailure(error)
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            handleLoadFailure(error)
        }

        private func handleLoadFailure(_ error: Error) {
            let nsError = error as NSError
            if nsError.domain == NSURLErrorDomain && nsError.code == NSURLErrorCancelled {
                return
            }
            Task { @MainActor in
                didFinishInitialLoad = false
                appState.isWebOffline = true
            }
        }

        func webView(
            _ webView: WKWebView,
            decidePolicyFor navigationAction: WKNavigationAction,
            decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
        ) {
            guard let url = navigationAction.request.url else {
                decisionHandler(.allow)
                return
            }

            let nativeSchemes: Set<String> = [
                "tg", "snssdk1233", "tiktok", "instagram", "youtube", "vnd.youtube",
                "twitter", "barcelona", "reddit", "duckduckgo", "itms-apps", "shortcuts"
            ]
            if let scheme = url.scheme?.lowercased(), scheme == "purepath" || nativeSchemes.contains(scheme) {
                if scheme == "purepath" {
                    Task { @MainActor in
                        appState.handleIncomingURL(url)
                    }
                } else {
                    UIApplication.shared.open(url)
                }
                decisionHandler(.cancel)
                return
            }

            let serverHost = URL(string: appState.serverURLString)?.host?.lowercased()
            let targetHost = url.host?.lowercased()
            let isExternal = navigationAction.targetFrame == nil || (targetHost != nil && serverHost != nil && targetHost != serverHost)

            if isExternal && (url.scheme == "https" || url.scheme == "http") {
                UIApplication.shared.open(url)
                decisionHandler(.cancel)
                return
            }

            decisionHandler(.allow)
        }
    }
}
