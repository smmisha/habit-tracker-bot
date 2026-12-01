import UIKit

@MainActor
enum HapticFeedback {
    private static let lightImpact = UIImpactFeedbackGenerator(style: .light)
    private static let mediumImpact = UIImpactFeedbackGenerator(style: .medium)
    private static let heavyImpact = UIImpactFeedbackGenerator(style: .heavy)
    private static let softImpact = UIImpactFeedbackGenerator(style: .soft)
    private static let rigidImpact = UIImpactFeedbackGenerator(style: .rigid)
    private static let selection = UISelectionFeedbackGenerator()
    private static let notification = UINotificationFeedbackGenerator()

    static func trigger(kind: String, style: String = "light") {
        switch kind {
        case "selection":
            selection.prepare()
            selection.selectionChanged()
        case "notification":
            notification.prepare()
            switch style {
            case "warning":
                notification.notificationOccurred(.warning)
            case "error":
                notification.notificationOccurred(.error)
            default:
                notification.notificationOccurred(.success)
            }
        default:
            let generator: UIImpactFeedbackGenerator
            switch style {
            case "medium":
                generator = mediumImpact
            case "heavy":
                generator = heavyImpact
            case "soft":
                generator = softImpact
            case "rigid":
                generator = rigidImpact
            default:
                generator = lightImpact
            }
            generator.prepare()
            generator.impactOccurred()
        }
    }
}
