-- C:\Users\MSI\.gemini\antigravity\scratch\roblox-android-rejoin\heartbeat.lua
-- Tuy chon (khong bat buoc): Dan vao thu muc autoexec cua executor (Delta/Codex/ArceusX/Fluxus...)
-- Gui tin hieu heartbeat + PlaceId/UniverseId + bao loi Disconnect (277/267/278...) ngay lap tuc ve Termux
-- Ho tro dong thoi 2 kenh: HTTP (127.0.0.1:8765) va File (writefile)

local PORT = 8765
local INTERVAL = 10 -- gui tin hieu moi 10 giay

if getgenv and getgenv().__RJ_HB_RUNNING then
    return
end
if getgenv then
    getgenv().__RJ_HB_RUNNING = true
end

local Players = game:GetService("Players")
local HttpService = game:GetService("HttpService")
local CoreGui = game:GetService("CoreGui")
local GuiService = game:GetService("GuiService")

local function getRequestFn()
    return request
        or http_request
        or (syn and syn.request)
        or (http and http.request)
        or (fluxus and fluxus.request)
end

local function httpGet(url)
    local req = getRequestFn()
    if req then
        local ok, res = pcall(function()
            return req({
                Url = url,
                Method = "GET",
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

local function buildQuery(name, userId, status, errMsg)
    local parts = {
        "id=" .. HttpService:UrlEncode(tostring(name)),
        "uid=" .. HttpService:UrlEncode(tostring(userId)),
        "pid=" .. HttpService:UrlEncode(tostring(game.PlaceId)),
        "gid=" .. HttpService:UrlEncode(tostring(game.GameId)),
        "status=" .. HttpService:UrlEncode(tostring(status or "ok")),
    }
    if errMsg and errMsg ~= "" then
        table.insert(parts, "info=" .. HttpService:UrlEncode(string.sub(tostring(errMsg), 1, 160)))
    end
    return table.concat(parts, "&")
end

local function sendHttp(endpoint, name, userId, status, errMsg)
    local url = string.format(
        "http://127.0.0.1:%d/%s?%s",
        PORT,
        endpoint,
        buildQuery(name, userId, status, errMsg)
    )
    return httpGet(url)
end

local function sendFile(name, userId, status, errMsg)
    if type(writefile) ~= "function" then
        return false, "no_writefile"
    end
    local filename = "rj_hb_" .. tostring(userId) .. ".json"
    local payload = HttpService:JSONEncode({
        id = tostring(name),
        uid = tostring(userId),
        pid = tostring(game.PlaceId),
        gid = tostring(game.GameId),
        job = tostring(game.JobId),
        status = tostring(status or "ok"),
        info = tostring(errMsg or ""),
        ts = os.time(),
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

    local disconnected = false
    local disconnectReason = ""

    local function reportDisconnect(reason)
        if disconnected then
            return
        end
        disconnected = true
        disconnectReason = tostring(reason or "ErrorPrompt")
        sendFile(player.Name, player.UserId, "disconnected", disconnectReason)
        sendHttp("disconnect", player.Name, player.UserId, "disconnected", disconnectReason)
    end

    -- Phat hien nhanh hop thoai loi Roblox (Error 277, 267, 278, 279, Kicked...)
    pcall(function()
        GuiService.ErrorMessageChanged:Connect(function(msg)
            if msg and msg ~= "" then
                reportDisconnect(msg)
            end
        end)
    end)

    pcall(function()
        local promptGui = CoreGui:FindFirstChild("RobloxPromptGui") or CoreGui:WaitForChild("RobloxPromptGui", 15)
        if promptGui then
            local overlay = promptGui:FindFirstChild("promptOverlay") or promptGui:WaitForChild("promptOverlay", 15)
            if overlay then
                local function checkChild(child)
                    if child and child.Name == "ErrorPrompt" then
                        local msgText = "ErrorPrompt"
                        pcall(function()
                            local errLabel = child:FindFirstChild("ErrorMessage", true)
                            if errLabel and errLabel.Text and errLabel.Text ~= "" then
                                msgText = errLabel.Text
                            end
                        end)
                        reportDisconnect(msgText)
                    end
                end
                for _, c in ipairs(overlay:GetChildren()) do
                    checkChild(c)
                end
                overlay.ChildAdded:Connect(checkChild)
            end
        end
    end)

    local first = true
    while true do
        local st = disconnected and "disconnected" or "ok"
        local ep = disconnected and "disconnect" or "ping"
        local okFile, infoFile = sendFile(player.Name, player.UserId, st, disconnectReason)
        local okHttp, infoHttp = sendHttp(ep, player.Name, player.UserId, st, disconnectReason)

        if first then
            first = false
            pcall(function()
                print(string.format(
                    "[RJ-HB] Active | id=%s | uid=%s | place=%s | http=%s(%s) | file=%s(%s)",
                    tostring(player.Name),
                    tostring(player.UserId),
                    tostring(game.PlaceId),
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
