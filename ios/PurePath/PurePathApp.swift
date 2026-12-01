import SwiftUI

@main
struct PurePathApp: App {
    @StateObject private var appState = AppState()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootContentView(appState: appState)
                .preferredColorScheme(.dark)
                .onOpenURL { url in
                    appState.handleIncomingURL(url)
                }
                .onChange(of: scenePhase) { _, newPhase in
                    if newPhase == .active {
                        appState.refreshBlockerStatus()
                    }
                }
        }
    }
}

private struct RootContentView: View {
    @ObservedObject var appState: AppState

    var body: some View {
        ZStack(alignment: .topTrailing) {
            Color(red: 0.043, green: 0.047, blue: 0.063)
                .ignoresSafeArea()

            if appState.isWebOffline {
                NativeOfflineInterceptView(appState: appState)
            } else {
                WebViewContainer(appState: appState)
                    .ignoresSafeArea(edges: .bottom)
            }

            // На экране перехвата скрываем кнопку настроек, чтобы не давать лёгкого выхода
            if !appState.isInterceptActive {
                Button {
                    HapticFeedback.trigger(kind: "impact", style: "light")
                    appState.isShowingSetup = true
                } label: {
                    Image(systemName: appState.appToken.isEmpty ? "exclamationmark.shield.fill" : "slider.horizontal.3")
                        .font(.system(size: 16, weight: .semibold))
                        .foregroundStyle(appState.appToken.isEmpty ? Color.yellow : Color.white.opacity(0.88))
                        .padding(10)
                        .background(.ultraThinMaterial, in: Circle())
                        .overlay(
                            Circle()
                                .stroke(Color.white.opacity(0.16), lineWidth: 1)
                        )
                }
                .padding(.top, 8)
                .padding(.trailing, 14)
                .accessibilityLabel("Настройки PurePath")
            }
        }
        .sheet(isPresented: $appState.isShowingSetup) {
            SetupSheetView(appState: appState)
        }
    }
}
