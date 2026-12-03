import SwiftUI

enum PetStyle {
  static let tint = Color(
    uiColor: UIColor { trait in
      trait.userInterfaceStyle == .dark
        ? UIColor(red: 0.55, green: 0.86, blue: 0.73, alpha: 1)
        : UIColor(red: 0.10, green: 0.36, blue: 0.27, alpha: 1)
    })
  static let page = Color(
    uiColor: UIColor { trait in
      trait.userInterfaceStyle == .dark
        ? UIColor(red: 0.06, green: 0.09, blue: 0.08, alpha: 1)
        : UIColor(red: 0.95, green: 0.96, blue: 0.93, alpha: 1)
    })
  static let surface = Color(uiColor: .secondarySystemGroupedBackground)
  static let secondaryText = Color(
    uiColor: UIColor { trait in
      trait.userInterfaceStyle == .dark
        ? UIColor(white: 0.74, alpha: 1) : UIColor(white: 0.36, alpha: 1)
    })
  static let onTint = Color(
    uiColor: UIColor { trait in
      trait.userInterfaceStyle == .dark ? .black : .white
    })
}

enum ResearchStyle {
  static let tint = Color(
    uiColor: UIColor { trait in
      trait.userInterfaceStyle == .dark
        ? UIColor(red: 0, green: 0.57, blue: 1, alpha: 1)
        : UIColor(red: 0, green: 0.34, blue: 0.72, alpha: 1)
    })
}

/// Health of a link or session. A badge always pairs it with text, so color
/// never carries the state alone.
enum Tone {
  case good, busy, idle, bad, recording, plain

  fileprivate var color: Color {
    switch self {
    case .good: return Color(uiColor: .systemGreen)
    case .bad, .recording: return Color(uiColor: .systemRed)
    case .busy, .idle, .plain: return Color(uiColor: .systemGray2)
    }
  }
}

struct StatusBadge: View {
  let text: String
  let tone: Tone
  @ScaledMetric(relativeTo: .subheadline) private var dot = 9.0

  var body: some View {
    HStack(spacing: 7) {
      switch tone {
      case .plain: EmptyView()
      case .busy: ProgressView().controlSize(.mini)
      default: Circle().fill(tone.color).frame(width: dot, height: dot)
      }
      Text(text)
    }.accessibilityElement(children: .combine)
  }
}

/// An inline message that belongs to the page, such as a meal receipt or a
/// low-battery warning.
struct Notice: View {
  let text: String
  let symbol: String
  var color = PetStyle.secondaryText

  var body: some View {
    Label {
      Text(text)
    } icon: {
      Image(systemName: symbol).foregroundStyle(color)
    }
    .font(.subheadline)
    .padding(.horizontal, 14).padding(.vertical, 12)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(PetStyle.surface, in: RoundedRectangle(cornerRadius: 14))
  }
}

/// A navigation row for the two tab roots. The icon follows the surrounding tint.
struct NavRow: View {
  let title: String
  let detail: String
  let symbol: String
  var status: String?
  var tone = Tone.plain
  @Environment(\.dynamicTypeSize) private var typeSize

  var body: some View {
    Group {
      if typeSize.isAccessibilitySize {
        VStack(alignment: .leading, spacing: 8) {
          HStack {
            icon
            Spacer()
            disclosure
          }
          labels
        }
      } else {
        HStack(spacing: 14) {
          icon
          labels
          Spacer(minLength: 2)
          disclosure
        }
      }
    }
    .padding(.horizontal, 16).padding(.vertical, 13).contentShape(Rectangle())
  }

  private var icon: some View {
    Image(systemName: symbol).font(.system(size: 17, weight: .medium))
      .foregroundStyle(.tint).frame(width: 36, height: 36)
      .background(.tint.opacity(0.12), in: RoundedRectangle(cornerRadius: 9))
      .accessibilityHidden(true)
  }

  private var disclosure: some View {
    Image(systemName: "chevron.right").font(.footnote.bold())
      .foregroundStyle(Color(uiColor: .tertiaryLabel)).accessibilityHidden(true)
  }

  private var labels: some View {
    VStack(alignment: .leading, spacing: 3) {
      Text(title).font(.headline)
      Text(detail).font(.subheadline).foregroundStyle(PetStyle.secondaryText)
      if let status {
        StatusBadge(text: status, tone: tone).font(.footnote.weight(.semibold)).monospacedDigit()
      }
    }
  }
}

/// Icon above a short title, for paired controls an operator taps without reading.
struct PadLabel: View {
  let title: String
  let symbol: String

  init(_ title: String, symbol: String) {
    self.title = title
    self.symbol = symbol
  }

  var body: some View {
    VStack(spacing: 6) {
      Image(systemName: symbol).font(.title3).accessibilityHidden(true)
      Text(title).font(.subheadline.weight(.semibold)).multilineTextAlignment(.center)
    }.frame(maxWidth: .infinity).padding(.vertical, 2)
  }
}

/// A list row that holds bordered buttons directly on the grouped background.
struct PadRow<Content: View>: View {
  @Environment(\.dynamicTypeSize) private var typeSize
  @ViewBuilder let content: Content

  var body: some View {
    let layout =
      typeSize.isAccessibilitySize
      ? AnyLayout(VStackLayout(spacing: 10)) : AnyLayout(HStackLayout(spacing: 10))
    layout { content }
      .controlSize(.large)
      .listRowInsets(EdgeInsets()).listRowBackground(Color.clear)
  }
}

extension CompanionModel {
  var linkTone: Tone {
    if linked { return .good }
    // The model reports progress and failures through one status string.
    let waiting = ["Looking for your keychain", "Searching nearby…", "Connecting…", "Reconnecting…"]
    if waiting.contains(status) { return .busy }
    return benchPaused || status == "Choose your keychain" ? .idle : .bad
  }
}
