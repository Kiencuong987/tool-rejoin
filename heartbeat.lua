-- C:\Users\MSI\.gemini\antigravity\scratch\roblox-android-rejoin\heartbeat.lua
-- Dan doan nay vao autoexec hoac dau script cua ban de bao tin hieu ve tool Python trong Termux
-- Ho tro dong thoi 2 kenh: HTTP (127.0.0.1:8765) + File (writefile) de khong bi Android 10 chan

local PORT = 8765
local INTERVAL = 10 -- gui tin hieu moi 10 giay

local Players = game:GetService("Players")
local HttpService = game:GetService("HttpService")

local function getRequestFn()
    return request or http_request or (syn and syn.request) or (http and http.request)
end

local function sendHttpHeartbeat(name, userId)
    local url = string.format(
        "http://127.0.0.1:%d/ping?id=%s&uid=%s",
        PORT,
        HttpService:UrlEncode(tostring(name)),
        HttpService:UrlEncode(tostring(userId))
    )

    local req = getRequestFn()
    if req then
        local ok, res = pcall(function()
            return req({
                Url = url,
                Method = "GET"
            })
        end)
        if ok and res then
            local code = res.StatusCode or res.status_code or 200
            return code == 200, "req:" .. tostring(code)
        end
        return false, "req_err"
    else
        local ok = pcall(function()
            game:HttpGet(url)
        end)
        return ok, ok and "httpget:ok" or "httpget_err"
    end
end

local function sendFileHeartbeat(name, userId)
    if type(writefile) ~= "function" then
        return false, "no_writefile"
    end
    local filename = "rj_hb_" .. tostring(userId) .. ".json"
    local payload = HttpService:JSONEncode({
        id = tostring(name),
        uid = tostring(userId),
        ts = os.time()
    })
    local ok = pcall(function()
        writefile(filename, payload)
    end)
    return ok, ok and filename or "write_err"
end

task.spawn(function()
    local player = Players.LocalPlayer
    while not player do
        task.wait(0.5)
        player = Players.LocalPlayer
    end

    local first = true
    while true do
        local okFile, infoFile = sendFileHeartbeat(player.Name, player.UserId)
        local okHttp, infoHttp = sendHttpHeartbeat(player.Name, player.UserId)

        if first then
            first = false
            pcall(function()
                print(string.format(
                    "[RJ-HB] Active | id=%s | uid=%s | http=%s(%s) | file=%s(%s)",
                    tostring(player.Name),
                    tostring(player.UserId),
                    tostring(okHttp),
                    tostring(infoHttp),
                    tostring(okFile),
                    tostring(infoFile)
                ))
            end)
        end

        task.wait(INTERVAL)
    end
end)
