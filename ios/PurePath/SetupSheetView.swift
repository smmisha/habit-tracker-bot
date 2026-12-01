import SwiftUI
import UIKit

struct SetupSheetView: View {
    @ObservedObject var appState: AppState
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL

    @State private var tokenDraft: String = ""
    @State private var serverDraft: String = ""
    @State private var copiedInterceptURL: Bool = false

    private var adguardProfileURL: URL {
        URL(string: "\(appState.normalizedServerURL(appState.serverURLString))/dns/adguard-family.mobileconfig")
            ?? URL(string: "\(AppState.defaultServerURL)/dns/adguard-family.mobileconfig")!
    }

    private var shortcutInstallURL: URL {
        URL(string: "\(appState.normalizedServerURL(appState.serverURLString))/shortcut/purepath.shortcut")
            ?? URL(string: "\(AppState.defaultServerURL)/shortcut/purepath.shortcut")!
    }

    var body: some View {
        NavigationStack {
            Form {
                Section("Синхронизация с Telegram-ботом") {
                    TextField("Токен из команды /app (pp1....)", text: $tokenDraft)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .font(.footnote.monospaced())

                    TextField("Адрес сервера", text: $serverDraft)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                        .font(.footnote.monospaced())

                    Button("Сохранить и подключить") {
                        HapticFeedback.trigger(kind: "notification", style: "success")
                        appState.saveServerURL(serverDraft)
                        appState.saveToken(tokenDraft)
                        appState.isWebOffline = false
                        dismiss()
                    }
                    .fontWeight(.semibold)
                }

                Section("1. Авто-перехват (Команды iOS)") {
                    Button("⚡ Установить готовую Команду iOS") {
                        HapticFeedback.trigger(kind: "impact", style: "light")
                        openURL(shortcutInstallURL)
                    }

                    Text("Открой встроенные «Команды» → Автоматизация → + → Приложение → выбери TikTok, Instagram, X, Telegram → «Открыто» и «Запуск немедленно» → действие «Запустить команду: PurePath Перехват». Резервная ссылка:")
                        .font(.footnote)
                        .foregroundStyle(.secondary)

                    HStack {
                        Text("purepath://intercept")
                            .font(.footnote.monospaced())
                        Spacer()
                        Button(copiedInterceptURL ? "Скопировано" : "Копировать") {
                            HapticFeedback.trigger(kind: "impact", style: "light")
                            UIPasteboard.general.string = "purepath://intercept"
                            copiedInterceptURL = true
                        }
                        .font(.footnote.weight(.semibold))
                    }

                    Button("Проверить стоп-экран прямо сейчас") {
                        HapticFeedback.trigger(kind: "impact", style: "medium")
                        appState.handleIncomingURL(URL(string: "purepath://intercept?app=Test")!)
                        dismiss()
                    }
                }

                Section("2. Блокировка 18+ во всех браузерах (DNS)") {
                    Text("Бесплатный профиль AdGuard Family DNS блокирует 18+ сайты и включает безопасный поиск сразу в Safari, Chrome, Telegram и других приложениях:")
                        .font(.footnote)
                        .foregroundStyle(.secondary)

                    Button("🌐 Установить бесплатный DNS-фильтр 18+") {
                        HapticFeedback.trigger(kind: "impact", style: "light")
                        openURL(adguardProfileURL)
                    }

                    Text("Нажми «Разрешить», затем открой Настройки → Профиль загружен → Установить.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            .navigationTitle("Настройка PurePath")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Готово") {
                        dismiss()
                    }
                }
            }
            .onAppear {
                tokenDraft = appState.appToken
                serverDraft = appState.serverURLString
            }
        }
    }
}
