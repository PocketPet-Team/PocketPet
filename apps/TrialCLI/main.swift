import Foundation
import TrialKit

do {
  let args = Array(CommandLine.arguments.dropFirst())
  guard args.count == 2 else {
    throw TrialError(
      "Usage: trial-replay <recovered|timeouts|lateFind|events.json> <parent-directory>")
  }
  let events: [TrialEvent]
  if let scenario = Scenario(rawValue: args[0]) {
    events = scenario.events
  } else {
    events = try JSONDecoder().decode(
      [TrialEvent].self,
      from: Data(contentsOf: URL(fileURLWithPath: args[0])))
  }
  var recorder = TrialRecorder()
  for event in events { try recorder.record(event) }
  let result = try recorder.export()
  let parent = URL(fileURLWithPath: args[1], isDirectory: true)
  try FileManager.default.createDirectory(at: parent, withIntermediateDirectories: true)
  let directory = parent.appendingPathComponent(result.runID)
  let wrapper = FileWrapper(
    directoryWithFileWrappers: result.files.mapValues(FileWrapper.init(regularFileWithContents:)))
  try wrapper.write(to: directory, options: .atomic, originalContentsURL: nil)
  print(directory.appendingPathComponent("trial.run.json").path)
} catch {
  FileHandle.standardError.write(Data("\(error.localizedDescription)\n".utf8))
  exit(1)
}
