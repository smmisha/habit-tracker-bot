import SwiftUI

struct NativeOfflineInterceptView: View {
    @ObservedObject var appState: AppState
    @State private var stage: OfflineStage = .prompt

    private enum OfflineStage {
        case prompt
        case choseGod
        case satanWarning
        case sosCards
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                HStack {
                    Text(badgeTitle)
                        .font(.caption.weight(.bold))
                        .foregroundStyle(Color(red: 0.33, green: 0.94, blue: 0.77))
                        .padding(.horizontal, 12)
                        .padding(.vertical, 6)
                        .background(Color(red: 0.33, green: 0.94, blue: 0.77).opacity(0.14), in: Capsule())

                    Spacer()

                    Text("Офлайн-защита")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }

                Text("Кому ты сейчас служишь?")
                    .font(.title.bold())
                    .foregroundStyle(.white)

                switch stage {
                case .prompt:
                    Text("Остановись на секунду до того, как пролистаешь ленту. Сейчас нет связи с сервером, но выбор всё равно перед тобой.")
                        .font(.subheadline)
                        .foregroundStyle(.white.opacity(0.75))

                    VStack(spacing: 12) {
                        Button {
                            HapticFeedback.trigger(kind: "notification", style: "success")
                            stage = .choseGod
                        } label: {
                            Text("🙏 Я поклоняюсь Иегове")
                                .font(.headline)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 15)
                                .background(Color(red: 0.0, green: 0.82, blue: 0.48), in: RoundedRectangle(cornerRadius: 14))
                                .foregroundStyle(.black)
                        }

                        Button {
                            HapticFeedback.trigger(kind: "notification", style: "warning")
                            stage = .satanWarning
                        } label: {
                            Text("⚠️ Я поклоняюсь Сатане")
                                .font(.subheadline.weight(.semibold))
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 13)
                                .background(Color.red.opacity(0.14), in: RoundedRectangle(cornerRadius: 14))
                                .overlay(
                                    RoundedRectangle(cornerRadius: 14)
                                        .stroke(Color.red.opacity(0.45), lineWidth: 1)
                                )
                                .foregroundStyle(Color(red: 1.0, green: 0.56, blue: 0.6))
                        }
                    }

                case .choseGod:
                    VStack(alignment: .leading, spacing: 12) {
                        Text("Ты выбрал верность Иегове и защитил чистоту сердца.")
                            .font(.headline)
                            .foregroundStyle(Color(red: 0.33, green: 0.94, blue: 0.77))
                        Text("Закрой ленту, убери телефон в другую комнату и переключись на полезное дело.")
                            .font(.subheadline)
                            .foregroundStyle(.white.opacity(0.8))

                        Button("🆘 Показать 3 шага SOS") {
                            stage = .sosCards
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(.indigo)

                        Button("🔄 Подключиться к серверу") {
                            appState.isWebOffline = false
                        }
                        .buttonStyle(.bordered)
                    }

                case .satanWarning:
                    VStack(alignment: .leading, spacing: 12) {
                        Text("Остановись и подумай")
                            .font(.headline)
                            .foregroundStyle(Color(red: 1.0, green: 0.56, blue: 0.6))
                        Text("Ты действительно хочешь променять чистую совесть перед Иеговой на несколько секунд иллюзии? Прямо сейчас ты ещё чист.")
                            .font(.subheadline)
                            .foregroundStyle(.white.opacity(0.85))

                        Button {
                            HapticFeedback.trigger(kind: "notification", style: "success")
                            stage = .sosCards
                        } label: {
                            Text("✋ Остановиться сейчас (3 шага SOS)")
                                .font(.headline)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 13)
                                .background(Color.green.opacity(0.85), in: RoundedRectangle(cornerRadius: 12))
                                .foregroundStyle(.black)
                        }

                        Button("🔄 Попробовать открыть трекер (когда появится сеть)") {
                            appState.isWebOffline = false
                        }
                        .buttonStyle(.bordered)
                    }
                    .padding(16)
                    .background(Color.red.opacity(0.1), in: RoundedRectangle(cornerRadius: 16))
                    .overlay(
                        RoundedRectangle(cornerRadius: 16)
                            .stroke(Color.red.opacity(0.35), lineWidth: 1)
                    )

                case .sosCards:
                    VStack(alignment: .leading, spacing: 12) {
                        offlineCard(
                            title: "1. Убери источник",
                            text: "Положи телефон в другую комнату экраном вниз или выйди сам. Пока источник под рукой, тяга держится дольше."
                        )
                        offlineCard(
                            title: "2. Пережди волну",
                            text: "Тяга нарастает, доходит до пика и спадает, как волна. Не спорь с ней: несколько минут медленно дыши и замечай ощущения."
                        )
                        offlineCard(
                            title: "3. Досмотри до конца",
                            text: "Представь не первые минуты, а то, что будет через час: пустота, чувство вины, обнулённый счётчик. Стоит ли оно того?"
                        )

                        Button("🔄 Подключиться к серверу") {
                            appState.isWebOffline = false
                        }
                        .buttonStyle(.borderedProminent)
                        .padding(.top, 4)
                    }
                }
            }
            .padding(20)
            .background(Color(red: 0.08, green: 0.09, blue: 0.13), in: RoundedRectangle(cornerRadius: 20))
            .overlay(
                RoundedRectangle(cornerRadius: 20)
                    .stroke(Color.white.opacity(0.12), lineWidth: 1)
            )
            .padding(16)
        }
    }

    private var badgeTitle: String {
        if case .intercept(let appName) = appState.route, !appName.isEmpty {
            return "🛡️ ПЕРЕХВАТ: \(appName.uppercased())"
        }
        return "🛡️ СТОП-ЭКРАН • PUREPATH"
    }

    private func offlineCard(title: String, text: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title)
                .font(.subheadline.bold())
                .foregroundStyle(.white)
            Text(text)
                .font(.caption)
                .foregroundStyle(.white.opacity(0.78))
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 12))
    }
}
