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
        let address = ProcessInfo.processInfo.environment["CHECK_ADDRESS"] ?? ""
        let printer = UIPrinter(url: URL(string: address)!)
        printer.contactPrinter { found in
            print("iOS \(UIDevice.current.systemVersion) reaches the printer: \(found), '\(printer.displayName)', "
                  + "\(printer.makeAndModel ?? "no model"), two-sided: \(printer.supportsDuplex), color: \(printer.supportsColor)")
            if !found { exit(1) }
            let info = UIPrintInfo.printInfo()
            info.jobName = "From iOS"
            info.outputType = .general
            info.duplex = .longEdge
            let job = UIPrintInteractionController.shared
            job.printInfo = info
            job.printingItem = Bundle.main.url(forResource: "document", withExtension: "pdf")
            job.print(to: printer) { _, done, error in
                print("iOS has printed: \(done) \(error.map { "\($0)" } ?? "")")
                exit(done ? 0 : 1)
            }
        }
    }
}
