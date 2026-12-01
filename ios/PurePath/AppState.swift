import Combine
import Foundation
import SafariServices

enum PurePathRoute: Equatable {
    case dashboard
    case sos
    case intercept(appName: String)

    var hashFragment: String {
        switch self {
        case .dashboard:
            return ""
        case .sos:
            return ""
        case .intercept(let appName):
            let trimmed = appName.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmed.isEmpty {
                return "#intercept"
            }
            let encoded = trimmed.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? trimmed
            return "#intercept?app=\(encoded)"
        }
    }
}

enum BlockerStatus: Equatable {
    case unknown
    case enabled
    case disabled
    case error(String)

    var title: String {
        switch self {
        case .unknown:
            return "Проверка статуса…"
        case .enabled:
            return "Включён в Safari"
        case .disabled:
            return "Выключен в настройках Safari"
        case .error(let msg):
            return "Не удалось проверить: \(msg)"
        }
    }
}

@MainActor
final class AppState: ObservableObject {
    static let defaultServerURL = "https://habit-tracker-bot-s7of.onrender.com"

    private static let tokenKey = "app_token"
    private static let serverURLKey = "purepath_server_url"

    @Published var appToken: String
    @Published var serverURLString: String
    @Published var route: PurePathRoute = .dashboard
    @Published var isShowingSetup: Bool = false
    @Published var isWebOffline: Bool = false
    @Published var blockerStatus: BlockerStatus = .unknown
    @Published var pendingInterceptCommand: (nonce: UUID, appName: String)?

    init() {
        self.appToken = KeychainStore.load(account: Self.tokenKey) ?? ""
        let storedURL = UserDefaults.standard.string(forKey: Self.serverURLKey) ?? Self.defaultServerURL
        self.serverURLString = storedURL.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            ? Self.defaultServerURL
            : storedURL
        refreshBlockerStatus()
    }

    var isInterceptActive: Bool {
        if case .intercept = route { return true }
        return false
    }

    var blockerExtensionIdentifier: String {
        let base = Bundle.main.bundleIdentifier ?? "dev.purepath.ios"
        return "\(base).blocker"
    }

    var webEntryURL: URL {
        let cleaned = normalizedServerURL(serverURLString)
        let suffix: String
        switch route {
        case .dashboard:
            suffix = "/dashboard"
        case .sos:
            suffix = "/webapp/index.html?tab=sos"
        case .intercept:
            suffix = "/dashboard\(route.hashFragment)"
        }
        return URL(string: "\(cleaned)\(suffix)") ?? URL(string: "\(Self.defaultServerURL)/dashboard")!
    }

    func normalizedServerURL(_ raw: String) -> String {
        var trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        while trimmed.hasSuffix("/") {
            trimmed.removeLast()
        }
        if trimmed.isEmpty {
            return Self.defaultServerURL
        }
        if !trimmed.hasPrefix("https://") && !trimmed.hasPrefix("http://") {
            trimmed = "https://\(trimmed)"
        }
        return trimmed
    }

    func saveToken(_ token: String) {
        let trimmed = token.trimmingCharacters(in: .whitespacesAndNewlines)
        appToken = trimmed
        KeychainStore.save(trimmed, account: Self.tokenKey)
    }

    func saveServerURL(_ url: String) {
        let normalized = normalizedServerURL(url)
        serverURLString = normalized
        UserDefaults.standard.set(normalized, forKey: Self.serverURLKey)
    }

    func handleIncomingURL(_ url: URL) {
        guard url.scheme?.lowercased() == "purepath" else { return }

        let host = (url.host ?? "").lowercased()
        let components = URLComponents(url: url, resolvingAgainstBaseURL: false)
        let queryItems = components?.queryItems ?? []

        func queryValue(_ name: String) -> String? {
            queryItems.first(where: { $0.name == name })?.value
        }

        if let token = queryValue("token"), !token.isEmpty {
            saveToken(token)
        }
        if let base = queryValue("server"), !base.isEmpty {
            saveServerURL(base)
        }

        switch host {
        case "intercept", "":
            let appName = queryValue("app") ?? ""
            isShowingSetup = false
            route = .intercept(appName: appName)
            pendingInterceptCommand = (UUID(), appName)
        case "sos":
            isShowingSetup = false
            route = .sos
        case "setup", "settings":
            route = .dashboard
            isShowingSetup = true
        default:
            isShowingSetup = false
            route = .dashboard
        }
    }

    func refreshBlockerStatus() {
        let identifier = blockerExtensionIdentifier
        SFContentBlockerManager.getStateOfContentBlocker(withIdentifier: identifier) { [weak self] state, error in
            Task { @MainActor in
                guard let self else { return }
                if let error {
                    self.blockerStatus = .error(error.localizedDescription)
                } else if state?.isEnabled == true {
                    self.blockerStatus = .enabled
                } else {
                    self.blockerStatus = .disabled
                }
            }
        }
    }

    func reloadBlockerRules() {
        let identifier = blockerExtensionIdentifier
        SFContentBlockerManager.reloadContentBlocker(withIdentifier: identifier) { [weak self] _ in
            Task { @MainActor in
                self?.refreshBlockerStatus()
            }
        }
    }
}
