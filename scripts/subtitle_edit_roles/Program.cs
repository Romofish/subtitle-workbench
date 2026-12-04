using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

if (args.Length != 1)
{
    return 1;
}

var request = JsonNode.Parse(File.ReadAllText(args[0]))!.AsObject();
var destination = request["responseFilePath"]!.GetValue<string>();
var result = new JsonObject { ["apiVersion"] = 1, ["status"] = "cancelled" };
try
{
    var profile = JsonNode.Parse(File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "role.json")))!;
    var selected = request["selectedIndices"]!.AsArray();
    var subtitle = request["subtitle"]!.AsObject();
    var paragraphs = subtitle["paragraphs"]!.AsArray();
    var header = subtitle["header"]?.GetValue<string>() ?? "";
    var section = Regex.Match(header, @"(?im)^\[V4\+ Styles\][ \t]*\r?$\n[\s\S]*?(?=^\[|\z)");

    // The host also sends an empty selection for its “all lines” mode.
    // An explicit selection and a styled ASS document are required.
    if (selected.Count > 0 && section.Success)
    {
        var actor = profile["actor"]?.GetValue<string>();
        var requestedStyle = profile["style"]?.GetValue<string>();
        var editable = selected.Select(index => paragraphs[index!.GetValue<int>()]!.AsObject())
            .Where(line => line["isComment"]?.GetValue<bool>() != true)
            .ToList();
        if (editable.Count > 0)
        {
            string? style = null;
            if (requestedStyle != null)
            {
                var colors = profile["color"]!.GetValue<string>();
                (header, style) = ResolveStyle(header, section, requestedStyle, colors,
                    editable[0]["extra"]?.GetValue<string>() ?? editable[0]["style"]?.GetValue<string>());
            }
            foreach (var line in editable)
            {
                if (actor != null)
                {
                    line["actor"] = actor;
                }
                if (style != null)
                {
                    line["style"] = style;
                    // Subtitle Edit 5.3 loads ASS event style names from Paragraph.Extra.
                    line["extra"] = style;
                }
            }
            result["status"] = "ok";
            result["undoDescription"] = profile["label"]!.GetValue<string>();
            result["subtitle"] = new JsonObject { ["paragraphs"] = paragraphs.DeepClone() };
            if (header != subtitle["header"]?.GetValue<string>())
            {
                result["subtitle"]!["header"] = header;
            }
        }
    }
}
catch (Exception exception)
{
    result = new JsonObject
    {
        ["apiVersion"] = 1,
        ["status"] = "error",
        ["message"] = "无法设置所选字幕的角色或样式。 " + exception.Message
    };
}

File.WriteAllText(destination, result.ToJsonString());
return 0;

static (string Header, string Style) ResolveStyle(string header, Match section, string requested,
    string color, string? current)
{
    var fields = Regex.Match(section.Value, @"(?im)^Format:[ \t]*([^\r\n]+)").Groups[1]
        .Value.Split(',').Select(field => field.Trim()).ToArray();
    var name = Array.FindIndex(fields, field => field.Equals("Name", StringComparison.OrdinalIgnoreCase));
    var primary = Array.FindIndex(fields, field => field.Equals("PrimaryColour", StringComparison.OrdinalIgnoreCase));
    var secondary = Array.FindIndex(fields, field => field.Equals("SecondaryColour", StringComparison.OrdinalIgnoreCase));
    if (name < 0 || primary < 0 || secondary < 0)
    {
        throw new InvalidDataException("ASS 的样式字段不完整。");
    }

    var matches = Regex.Matches(section.Value, @"(?im)^Style:[ \t]*([^\r\n]+)").ToArray();
    var styles = new Dictionary<string, string[]>(StringComparer.OrdinalIgnoreCase);
    foreach (var match in matches)
    {
        var values = match.Groups[1].Value.Split(',');
        if (values.Length == fields.Length)
        {
            styles.TryAdd(values[name].Trim(), values);
        }
    }
    if (styles.TryGetValue(requested, out var existing))
    {
        return (header, existing[name].Trim());
    }

    styles.TryGetValue("Default", out var basis);
    if (requested == "白字" && basis != null &&
        IsOpaqueWhite(basis[primary]) && IsOpaqueWhite(basis[secondary]))
    {
        return (header, basis[name].Trim());
    }
    basis ??= styles.GetValueOrDefault(current ?? "") ?? styles.Values.FirstOrDefault();
    if (basis == null)
    {
        throw new InvalidDataException("ASS 中没有可复用的样式。");
    }

    var copy = (string[])basis.Clone();
    copy[name] = requested;
    copy[primary] = color;
    copy[secondary] = color;
    var lastStyle = matches[^1];
    var newline = header.Contains("\r\n", StringComparison.Ordinal) ? "\r\n" : "\n";
    var updated = header.Insert(section.Index + lastStyle.Index + lastStyle.Length,
        newline + "Style: " + string.Join(',', copy));
    return (updated, requested);
}

static bool IsOpaqueWhite(string value)
{
    var color = value.Trim().TrimEnd('&');
    return color.Equals("&H00FFFFFF", StringComparison.OrdinalIgnoreCase) ||
           color.Equals("&HFFFFFF", StringComparison.OrdinalIgnoreCase) || color == "16777215";
}
