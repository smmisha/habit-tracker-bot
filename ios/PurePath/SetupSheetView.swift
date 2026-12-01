import SwiftUI
import UIKit

struct SetupSheetView: View {
    @ObservedObject var appState: AppState
    @Environment(\.dismiss) private var dismiss

    @State private var tokenDraft: String = ""
    @State private var serverDraft: String = ""
    @State private var copiedInterceptURL: Bool = false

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
                        appState.saveServerURL(serverDraft)
                        appState.saveToken(tokenDraft)
                        appState.isWebOffline = false
                        dismiss()
                    }
                    .fontWeight(.semibold)
                }

                Section("1. Блокировщик в Safari") {
                    HStack {
                        Text("Статус расширения")
                        Spacer()
                        Text(appState.blockerStatus.title)
                            .foregroundStyle(appState.blockerStatus == .enabled ? .green : .orange)
                            .font(.footnote)
                    }

                    Text("Открой на iPhone: Настройки → Приложения → Safari → Расширения → PurePath Blocker → Вкл.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)

                    Button("Обновить статус и правила") {
                        appState.reloadBlockerRules()
                    }
                }

                Section("2. Авто-перехват соцсетей (без «Отмены»)") {
                    Text("Открой встроенные «Команды» → Автоматизация → + → Приложение → выбери TikTok, Instagram, X, браузеры → «Открыто» и «Запуск немедленно» → действие «Открыть URL»:")
                        .font(.footnote)
                        .foregroundStyle(.secondary)

                    HStack {
                        Text("purepath://intercept")
                            .font(.footnote.monospaced())
                        Spacer()
                        Button(copiedInterceptURL ? "Скопировано" : "Копировать") {
                            UIPasteboard.general.string = "purepath://intercept"
                            copiedInterceptURL = true
                        }
                        .font(.footnote.weight(.semibold))
                    }

                    Button("Проверить стоп-экран прямо сейчас") {
                        appState.handleIncomingURL(URL(string: "purepath://intercept?app=Test")!)
                        dismiss()
                    }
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
                appState.refreshBlockerStatus()
            }
        }
    }
}
