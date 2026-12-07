-- C:\Users\MSI\.gemini\antigravity\scratch\roblox-android-rejoin\heartbeat.lua
-- Dan doan nay vao dau script cua ban de bao tin hieu ve tool Python trong Termux

local PORT = 8765
local INTERVAL = 15 -- gui tin hieu moi 15 giay

local Players = game:GetService("Players")
local HttpService = game:GetService("HttpService")

local function getRequestFn()
    return request or http_request or (syn and syn.request) or (http and http.request)
end

local function sendHeartbeat(name, userId)
    local url = string.format(
        "http://127.0.0.1:%d/ping?id=%s&uid=%s",
        PORT,
        HttpService:UrlEncode(tostring(name)),
        HttpService:UrlEncode(tostring(userId))
    )

    local req = getRequestFn()
    if req then
        pcall(function()
            req({
                Url = url,
                Method = "GET"
            })
        end)
    else
        pcall(function()
            game:HttpGet(url)
        end)
    end
end

task.spawn(function()
    local player = Players.LocalPlayer
    while not player do
        task.wait(0.5)
        player = Players.LocalPlayer
    end

    while true do
        sendHeartbeat(player.Name, player.UserId)
        task.wait(INTERVAL)
    end
end)
