// Prints a document the way any iPhone app does, with iOS's own AirPrint.  try_system_printing.py --ios builds it for
// Apple's iPhone simulator, puts document.pdf into it and names the printer in CHECK_ADDRESS.
import SwiftUI
import UIKit

@main
struct PrintCheck: App {
    var body: some Scene {
        WindowGroup { Text("Printing").onAppear(perform: printDocument) }
    }

    func printDocument() {
        NSSetUncaughtExceptionHandler { print("iOS ended the app: \($0.name.rawValue), \($0.reason ?? "no reason given")") }
        let address = ProcessInfo.processInfo.environment["CHECK_ADDRESS"] ?? ""
        let printer = UIPrinter(url: URL(string: address)!)
        printer.contactPrinter { found in
            print("iOS \(UIDevice.current.systemVersion) reaches the printer: \(found), '\(printer.displayName)', "
                  + "\(printer.makeAndModel ?? "no model"), two-sided: \(printer.supportsDuplex), color: \(printer.supportsColor)")
            if !found { exit(1) }
            DispatchQueue.main.async { send(to: printer) }
        }
    }
}

@MainActor let steps = Steps()                               // the print controller does not keep its delegate alive

@MainActor func send(to printer: UIPrinter) {
    let info = UIPrintInfo.printInfo()
    info.jobName = "From iOS"
    info.outputType = .general
    info.duplex = .none                                      // iOS 18 would print on both sides here, iOS 26 never does
    let job = UIPrintInteractionController.shared
    job.delegate = steps
    job.printInfo = info
    job.printingItem = Bundle.main.url(forResource: "document", withExtension: "pdf")
    let begun = job.print(to: printer) { _, done, error in
        print("iOS has printed: \(done) \(error.map { "\($0)" } ?? "")")
        DispatchQueue.main.asyncAfter(deadline: .now() + 15) { exit(done ? 0 : 1) }      // nobody closes an app at once
    }
    print("iOS takes the document: \(begun)")
    if !begun { exit(1) }
    DispatchQueue.main.asyncAfter(deadline: .now() + 300) {
        print("iOS has not finished after five minutes.")
        exit(1)
    }
}

/// Says how far iOS has come.
final class Steps: NSObject, UIPrintInteractionControllerDelegate {
    func printInteractionController(_ controller: UIPrintInteractionController, choosePaper papers: [UIPrintPaper]) -> UIPrintPaper {
        let best = UIPrintPaper.bestPaper(forPageSize: CGSize(width: 595, height: 842), withPapersFrom: papers)
        print("iOS offers paper of \(papers.map { size($0) }.joined(separator: ", ")), and the app takes \(size(best))")
        return best
    }

    func size(_ paper: UIPrintPaper) -> String {
        "\(Int((paper.paperSize.width / 72 * 25.4).rounded())) x \(Int((paper.paperSize.height / 72 * 25.4).rounded())) mm"
    }

    func printInteractionControllerWillStartJob(_ controller: UIPrintInteractionController) {
        print("iOS starts the job")
    }

    func printInteractionControllerDidFinishJob(_ controller: UIPrintInteractionController) {
        print("iOS has sent the job")
    }
}
